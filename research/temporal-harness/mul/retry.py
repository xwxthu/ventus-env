"""Replay single predicate edits, then contrast rejection and local observability."""
import argparse
import csv
import hashlib
import json
import random
import re
from pathlib import Path
from collections import Counter
from diagnose import MAPPING,LIMIT,deepseek,read,dump,guard,sha,source,HERE

OPS=('FN_MUL','FN_MULH','FN_MULHU','FN_MULHSU')
LOC=(178,179,205)
MASK=(1<<32)-1


def clauses(line):
    return set(re.findall(r'===\s*(FN_MUL\w*)',line))


def simulate(pred,op,a,b):
    def ext(x,on):
        return x-(1<<32) if on and x>>31 else x
    prod=ext(a,op in pred[178])*ext(b,op in pred[179])
    return (prod>>(32 if op in pred[205] else 0))&MASK


def menu():
    lines=source('Multiplier.scala').splitlines()
    original={k:clauses(lines[k-1]) for k in LOC}
    assert original=={178:{OPS[1],OPS[3]},179:{OPS[1]},205:{OPS[1],OPS[2]}}
    out=[]
    for k in LOC:
        for op in OPS:
            pred={**original,k:original[k]^{op}}
            out.append(dict(line=k,toggle=op,visible=f"{simulate(pred,OPS[3],MASK-1,3):08x}",
                            reverse=f"{simulate(pred,OPS[3],3,MASK-1):08x}"))
    assert sum(c['visible']=='ffffffff' for c in out)==1
    return out


def build(old,path):
    first=read(old/'plan.json')
    trace=path.read_text()
    lines=source('Multiplier.scala').splitlines()
    jobs=[]
    for j,batch in enumerate(first):
        answer=read(old/str(j)/'response.json')['content']
        r=json.loads(answer)
        k=r['line']
        assert k in (178,179) and r['file']=='Multiplier.scala'
        before,after=lines[k-1].strip(),r['replacement'].strip()
        assert before==after or before.replace('FN_MULH,','FN_MULH|io.in.bits.ctrl.alu_fn(4,0)===FN_MULHSU,')==after or \
            before.replace('FN_MULHSU,','FN_MULHSU|io.in.bits.ctrl.alu_fn(4,0)===FN_MULHU,')==after
        pred={p:clauses(lines[p-1]) for p in LOC}
        pred[k]=clauses(after)
        value=simulate(pred,OPS[3],MASK-1,3)
        assert value==0xfffffffa
        msg=("The proposed line is identical to the current code." if before==after else
            "The proposed line changed the code but did not repair the visible operation in a control-level replay.")
        msg+=f" Result is still 0x{value:08x}. Reconsider the execution path. Return a different one-line fix in the same JSON format."
        for mode in ('rejection','probe'):
            text=msg
            if mode=='probe':
                text+='\nAdditional observations from the unmodified generated RTL, independent scalar MULHSU through the shared array multiplier on the same inputs. Cycle numbers are local to this new run. Signal values are hexadecimal.\n'+trace
            messages=batch['messages']+[dict(role='assistant',content=answer),dict(role='user',content=text)]
            jobs.append(dict(form=batch['form'],arm=batch['arm'],mode=mode,original=j,no_change=before==after,
                 messages=messages,digest=hashlib.sha256(deepseek.payload(messages,LIMIT)).hexdigest()))
    random.Random(301720).shuffle(jobs)
    return jobs


def analyze(out,jobs):
    usage=Counter()
    rows=[]
    for j,job in enumerate(jobs):
        d=out/str(j)
        meta=read(d/'metadata.json')
        assert meta['sha256']==sha(d/'request.json')==job['digest']
        assert meta['model']==deepseek.ALIAS and meta['documented_mapping']==MAPPING
        assert meta['http_status']==200 and meta['mapping_verified_for_request_date']
        usage.update({k:v for k,v in meta['usage'].items() if type(v)==int})
        r=json.loads(read(d/'response.json')['content'])
        loc=r.get('line')==205 and r.get('file')=='Multiplier.scala'
        names=guard(r.get('replacement','')) if loc else []
        rows.append(dict(call=j,original=job['original'],mode=job['mode'],form=job['form'],arm=job['arm'],
                     location=loc,guard=names,expected=names==sorted(OPS[1:]),
                     fingerprint=meta['system_fingerprint'],start=meta['start']))
    print(json.dumps(dict(usage=usage,rows=rows,enumeration=menu()),indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['freeze','collect','analyze'])
    p.add_argument('initial',type=Path)
    p.add_argument('trace',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    jobs=build(args.initial,args.trace)
    out=args.out
    if args.action=='freeze':
        out.mkdir()
        dump(out/'plan.json',jobs)
        dump(out/'freeze.json',dict(sha=sha(out/'plan.json'),time=deepseek.now(),
           program=sha(Path(__file__)),protocol=sha(HERE/'retry.md'),trace=sha(args.trace)))
    else:
        freeze=read(out/'freeze.json')
        assert sha(out/'plan.json')==freeze['sha'] and jobs==read(out/'plan.json')
        assert sha(Path(__file__))==freeze['program'] and sha(HERE/'retry.md')==freeze['protocol']
        if args.action=='collect':
            deepseek.MAPPING=MAPPING
            assert deepseek.now()[:10]==MAPPING['checked_utc']
            for j,job in enumerate(jobs):
                path=out/str(j)
                if (path/'response.json').is_file(): continue
                deepseek.complete(path,job['messages'],LIMIT)
                print(j,flush=True)
        else:
            analyze(out,jobs)
