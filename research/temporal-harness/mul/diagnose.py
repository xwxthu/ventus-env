"""Collect and check bounded one-line diagnoses on the unmodified R13 hardware."""
from pathlib import Path
from collections import Counter
import argparse
import hashlib
import json
import random
import re
import struct
import subprocess
import sys

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[2]
sys.path.insert(0,str(HERE.parent))
from study import MAPPING,deepseek,dump,read,sha
REV='2f5896c0f3bf131791889fded7b135d5e1cc23f4'
LIMIT=768
SYS="""Diagnose a real arithmetic implementation failure in this public Chisel design. Identify a concrete DUT source defect that explains the wrong host word. Return one JSON object with keys file (basename), line (integer), replacement (one complete replacement source line with the original surrounding syntax), explanation (brief), and test (a new operand pair as two hex strings). Do not edit the test, checker or reference. Keep existing names and style, including equality and bitwise operators."""
SPEC="""A single warp uses 32-bit elements. MUL returns the low word. MULH, MULHU, and MULHSU return the high word of signed times signed, unsigned times unsigned, and signed times unsigned respectively. In a scalar instruction the first multiplicand is rs1. In a vector instruction it is vs2, the second is vs1 or rs1. The register file presents source 1 and 2 as in1 and in2; the selected execution path may swap them. Input memory words at offsets 0 and 4 are 0xfffffffe and 0x00000003. All lanes, if used, are active. The first result word is at byte offset 128. Source excerpts follow with original line numbers."""
RANGES={'DecodeUnit.scala':[(82,89),(222,225),(372,379),(587,594)],
        'execution.scala':[(188,214),(309,323)],'ALU.scala':[(40,46),(56,56)],
        'Multiplier.scala':[(149,159),(178,179),(186,208)]}


def source(name,rev=REV):
    return subprocess.check_output(['git','-C',REPO/'gpgpu','show',rev+':ventus/src/pipeline/'+name],text=True)


def snippets():
    parts=[]
    for name,ranges in RANGES.items():
        parts.append(name)
        lines=source(name).splitlines()
        for a,b in ranges:
            for k in range(a,b+1):
                code=lines[k-1].split('//')[0].strip()
                if code: parts.append(f"{k} {code}")
    return '\n'.join(parts)


def host(d):
    w=struct.unpack('<64I',(d/'result.bin').read_bytes())
    assert w[:2]==(0xfffffffe,3)
    return f'0x{w[32]:08x}'


def plan(data):
    code=snippets()
    jobs=[]
    for form in ['scalar','vv','vx']:
        d=data/('mulhsu-'+form)
        path=d/'nocache-00'
        asm=(d/'test.S').read_text().split('probe:\n')[1].split('1:')[0]
        asm=asm.split('endprg')[0].strip()
        lines=(path/'sim.log').read_text().splitlines()
        errors=[x for x in lines if 'GVM ERROR[' in x]
        assert errors
        dispatch=[x for x in lines if 'GVM retire:' in x and 'MULHSU' in x]
        before=[x for x in lines if 'GVM retire:' in x and '0x8000001' in x]
        extra=[*dict.fromkeys(before+dispatch)]
        if form=='scalar':
            extra.append(next(x for x in errors if 'ERROR[STORE]' in x))
        controls=[f'With {op.upper()} instead and the same inputs, the host read {host(data/(op+"-"+form)/"nocache-00")}.'
                  for op in ['mul','mulh','mulhu']]
        for arm in ['host','first','context']:
            given=[SPEC,code,'Assembly from probe entry:',asm,'Host read '+host(path)+', expected 0xffffffff.']
            if arm!='host': given.append(errors[0])
            if arm=='context': given.extend(extra+controls)
            messages=[dict(role='system',content=SYS),dict(role='user',content='\n'.join(given))]
            jobs.append(dict(form=form,arm=arm,digest=hashlib.sha256(deepseek.payload(messages,LIMIT)).hexdigest(),messages=messages))
    random.Random(10403).shuffle(jobs)
    return jobs


def guard(text):
    code=re.sub(r'\s+','',text.split('//')[0])
    match=re.fullmatch(r'Mux\((.+),result\(2\*len-1,len\),result\(xlen,0\)\)\)',code)
    if not match: return []
    found=[]
    for token in match[1].split('|'):
        cond=re.fullmatch(r'\(*func===(FN_MUL(?:HSU|HU|H)?)\)*',token)
        if not cond: return []
        found.append(cond.group(1))
    return sorted(set(found))


def judge(out,jobs):
    rows=[]
    usage=Counter()
    for j,job in enumerate(jobs):
        path=out/str(j)
        meta=read(path/'metadata.json')
        assert meta['sha256']==job['digest']==sha(path/'request.json')
        assert meta['documented_mapping']==MAPPING and meta['mapping_verified_for_request_date']
        assert meta['http_status']==200 and meta['model']==deepseek.ALIAS
        usage.update({k:v for k,v in meta['usage'].items() if type(v)==int})
        try:
            result=json.loads(read(path/'response.json')['content'])
            location=result.get('file')=='Multiplier.scala' and result.get('line')==205
            names=guard(result.get('replacement','')) if location else []
        except (ValueError,AttributeError):
            location,names=False,[]
        rows.append(dict(j=j,form=job['form'],arm=job['arm'],location=location,names=names,
                         expected=names==['FN_MULH','FN_MULHSU','FN_MULHU'],
                         fingerprint=meta['system_fingerprint'],start=meta['start']))
    print(json.dumps(dict(rows=rows,usage=usage),indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['freeze','collect','judge'])
    p.add_argument('r13',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    jobs=plan(args.r13)
    out=args.out
    if args.action=='freeze':
        out.mkdir()
        dump(out/'plan.json',jobs)
        dump(out/'freeze.json',dict(sha=sha(out/'plan.json'),program=sha(Path(__file__)),
             protocol=sha(HERE/'README.md'),time=deepseek.now(),rev=REV))
    else:
        freeze=read(out/'freeze.json')
        assert freeze['sha']==sha(out/'plan.json') and read(out/'plan.json')==jobs
        assert freeze['program']==sha(Path(__file__)) and freeze['protocol']==sha(HERE/'README.md')
        if args.action=='collect':
            assert deepseek.now()[:10]==MAPPING['checked_utc']
            deepseek.MAPPING=MAPPING
            for j,job in enumerate(jobs):
                path=out/str(j)
                if (path/'response.json').is_file(): continue
                deepseek.complete(path,job['messages'],LIMIT)
                print(j,flush=True)
        else:
            judge(out,jobs)
