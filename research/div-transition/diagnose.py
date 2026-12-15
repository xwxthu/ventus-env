"""Two real failure cases, one attempt per evidence condition. No model text is run."""
from pathlib import Path
from collections import Counter
import json
import argparse
import subprocess
import sys
import random
import struct
import hashlib
import re

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'temporal-harness'))
from study import MAPPING,LIMIT,deepseek,dump,read,sha
REV='2f5896c0f3bf131791889fded7b135d5e1cc23f4'
BUDGET=1024
PROMPT="""Find the hardware bug in the supplied Chisel divider. Propose a minimal general fix changing at most three existing lines without adding lines or changing the design interface. Return a JSON object with keys "edits" (list of objects with line number "line" and complete single-line "replacement"), "reason", and "test" (a different operand pair). No other edits. Do not assume a missing checker entry itself causes the numerical DUT failure."""
SPEC="""This is a real public 32-bit design. RV32 division rounds towards zero. Signed remainder follows the dividend. On division by zero return all ones for the quotient and the dividend for the remainder. Signed overflow returns the dividend for the quotient and zero for the remainder. A host word produced by this program differed from the architectural reference. The local module receives operands a and d and a signed flag, and returns quotient q and remainder r. The log checker may also report missing instruction types. Diagnose the numerical mismatch only."""


def plan(hw,trace):
    source=subprocess.check_output(['git','-C',HERE.parents[1]/'gpgpu','show',
        REV+':ventus/src/pipeline/IntDivMod.scala'],text=True)
    code='\n'.join(f'{i} {l.split("//")[0].strip()}' for i,l in enumerate(source.splitlines(),1)
                   if i>=12 and l.split('//')[0].strip())
    samples=trace.read_text().splitlines()
    jobs=[]
    for case,sub,indices,ref in [('quotient','r13-div/divu-scalar',{5},0xffffffff),
                                 ('remainder','r13-edge/zero_rem-scalar',{1,2,3,4},0)]:
        d=hw/sub
        r=d/'nocache-05'
        x=struct.unpack('<64I',(r/'result.bin').read_bytes())
        asm=(d/'test.S').read_text().split('probe:\n')[1].split('endprg')[0].strip()
        data=f'Input words are 0x{x[0]:08x}, 0x{x[1]:08x}; host got 0x{x[32]:08x} expected 0x{ref:08x}.'
        logs='\n'.join(l for l in (r/'sim.log').read_text().splitlines() if 'GVM ERROR[' in l)
        assert f'data=0x{ref:08x}' in logs
        detail='''Independent local run with bounded output stalls. Fields per rising edge before updating: request index, clock number, reset, valid_in, ready_in, valid_out, ready_out, state, count register, retained smaller-dividend flag, overflow register, a, d, q, r. Last four fields hex. q,r only valid on valid_out.'''
        if case=='remainder':
            detail+=' Local replay compares signed 0x80000000 / 0xffffffff after unsigned 1 / 2 and after unsigned 5 / 2.'
        else:
            detail+=' Local replay is unsigned.'
        local='\n'.join(l for l in samples if int(l.split()[0]) in indices)
        for mode in ('host','errors','trace'):
            msg=[SPEC,code,asm,data]
            if mode!='host': msg+=[logs]
            if mode=='trace': msg+=[detail,local]
            messages=[dict(role='system',content=PROMPT),dict(role='user',content='\n'.join(msg))]
            jobs.append(dict(case=case,mode=mode,messages=messages,
                 digest=hashlib.sha256(deepseek.payload(messages,BUDGET)).hexdigest()))
    random.Random(1490).shuffle(jobs)
    return jobs


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['freeze','collect','summarize'])
    p.add_argument('hw',type=Path)
    p.add_argument('trace',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    out=args.out
    jobs=plan(args.hw,args.trace)
    if args.action=='freeze':
        out.mkdir()
        dump(out/'plan.json',jobs)
        dump(out/'freeze.json',dict(time=deepseek.now(),rev=REV,sha=sha(out/'plan.json'),source=sha(Path(__file__)),
            protocol='One request per context. Require both full-width iteration and storage on quotient, and history-independent overflow preserving divide-by-zero on remainder. Inspect proposed text separately. Never compile it.'))
        sys.exit()
    saved=read(out/'freeze.json')
    assert saved['sha']==sha(out/'plan.json') and read(out/'plan.json')==jobs
    assert saved['source']==sha(Path(__file__))
    if args.action=='collect':
        deepseek.MAPPING=MAPPING
        assert deepseek.now()[:10]==MAPPING['checked_utc']
        for j,job in enumerate(jobs):
            d=out/str(j)
            if (d/'response.json').exists(): continue
            deepseek.complete(d,job['messages'],BUDGET)
            print(j,flush=True)
    else:
        rows=[]
        usage=Counter()
        for j,job in enumerate(jobs):
            d=out/str(j)
            meta=read(d/'metadata.json')
            assert meta['sha256']==sha(d/'request.json')==job['digest']
            assert meta['model']==deepseek.ALIAS and meta['mapping_verified_for_request_date']
            assert meta['http_status']==200 and meta['documented_mapping']==MAPPING
            proposal=json.loads(read(d/'response.json')['content'])
            usage.update({k:v for k,v in meta['usage'].items() if type(v)==int})
            rows.append(dict(call=j,case=job['case'],mode=job['mode'],proposal=proposal))
        print(json.dumps(dict(usage=usage,rows=rows),indent=2))
