"""Freeze a paired study, collect rankings, or replay scores without networking."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import argparse
import itertools
import json
import random
import shutil
import hashlib
import time
import sys
import csv
import threading

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"gvm-harness"))
import deepseek
from modules import NAMES, S, R, SPECS, sites, change
from bench import dump

SEED=2026121501
ARMS=['last','first','ports','local','state']
LIMIT=256
REPEATS=2
MAPPING=dict(checked_utc='2026-12-15',version='DeepSeek-V4.1-Flash-1214',
             source='https://api-docs.deepseek.com/zh-cn/quick_start/pricing/')
SYSTEM="""Debug one public SystemVerilog module by ranking allowed edits. Exactly one site was changed. Choose the three distinct edits most likely to restore the specified behavior, best first. Each edit acts alone on the given code. Reply with a JSON object containing only the key "rank" and a list of three integer edit IDs in 1..12. No explanation."""
RULES="""One site is one substring at a 1-based line and column. x and y are packed hex. Index t starts at 0. Any state pair is [before,after] the edge. Signals are sampled before the edge. A trace excerpt may omit every differing output. The full input sequence contains at least one failure. Infer the intended implementation from the specification, faulty source and observations."""


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_bytes())


def plan(data):
    rng = random.Random(SEED)
    jobs = []
    for rep,m in itertools.product(range(REPEATS),NAMES):
        src=(data/m/"gold/dut.sv").read_text()
        edits=sites(m,src)
        for i in range(12):
            case=f'{i:02d}'
            d=data/m/case
            faulty=(d/"dut.sv").read_text()
            assert faulty==change(src,edits,[i])
            v=read(d/"visible.json")
            # Only the visible sequence can be used for observation selection.
            first=next(r['t'] for r in v if r['actual']!=r['expected'])
            state=next((r['t'] for r in v if r['state']!=r['ref_state']),first)
            order=list(range(12))
            rng.shuffle(order)
            menu=[]
            for k,j in enumerate(order,1):
                p,a,b=edits[j]
                if i==j:
                    a,b=b,a
                if p>edits[i][0]:
                    p+=len(edits[i][2])-len(edits[i][1])
                assert faulty[p:p+len(a)]==a
                pair=sorted({i} ^ {j})
                assert faulty[:p]+b+faulty[p+len(a):]==change(src,edits,pair)
                line=faulty[:p].count('\n')+1
                col=p-faulty.rfind('\n',0,p)
                menu.append(f"{k}. L{line} C{col}: {a} -> {b}")
            code='\n'.join(f'{k:2d} {line}' for k,line in enumerate(faulty.splitlines(),1))
            prompt='\n'.join([SPECS[m],RULES,code,*menu,"Inputs: "+' '.join(r['x'] for r in v)])
            for arm in ARMS if m in (S,R) else ARMS[:4]:
                t=min(first,state) if arm=='state' else first
                rows={'last':v[-1:],'first':v[t:t+1]}.get(arm,v[max(0,t-2):t+2])
                fields=['t','actual','expected']
                if arm in ('local','state'):
                    fields+=['signals']
                    if m in (S,R):
                        fields+=['state']
                if arm=='state':
                    fields+=['ref_state']
                evidence=[{f:r[f] for f in fields} for r in rows]
                desc={'last':'Final sample','first':'First output mismatch',
                      'state':'Window at first output or state mismatch, ref_state is the specified state',
                      'local':'Window at first output mismatch','ports':'Window at first output mismatch'}[arm]
                messages=[dict(role="system",content=SYSTEM),dict(role="user",content=prompt+'\n'+desc+': '+json.dumps(evidence))]
                jobs.append(dict(module=m,case=case,rep=rep,arm=arm,order=order,
                                 digest=hashlib.sha256(deepseek.payload(messages,LIMIT)).hexdigest(),messages=messages))
    rng.shuffle(jobs)
    return jobs


def freeze(data,out,pricing):
    out.mkdir()
    inputs=out/'inputs'
    inputs.mkdir()
    for f in [HERE/name for name in ('study.py','bench.py','modules.py','README.md')]+[Path(deepseek.__file__),pricing]:
        shutil.copy2(f,inputs/f.name)
    assert MAPPING['version'] in pricing.read_text()
    jobs=plan(data)
    dump(out/"plan.json",jobs)
    dump(out/"freeze.json",dict(mapping=MAPPING,seed=SEED,n=len(jobs),
         inputs={f.name:sha(f) for f in inputs.iterdir()},
         sha=sha(out/"plan.json"),time=deepseek.now(),
         data={str(f.relative_to(data)):sha(f) for f in sorted(data.rglob('*')) if f.is_file()}))
    print(len(jobs),sha(out/'freeze.json'))


def verify(out,data):
    meta=read(out/"freeze.json")
    for file,h in meta['data'].items():
        assert sha(data/file)==h,file
    for file,h in meta['inputs'].items():
        assert sha(out/'inputs'/file)==h,file
    assert sha(out/"plan.json")==meta['sha']
    jobs=read(out/"plan.json")
    assert jobs==plan(data) and len(jobs)==meta['n']
    return jobs


def collect(out,data,workers):
    jobs=verify(out,data)
    assert deepseek.now()[:10]==MAPPING['checked_utc']
    deepseek.MAPPING=MAPPING
    for f in (Path(__file__),HERE/'modules.py',HERE/'bench.py',Path(deepseek.__file__)):
        assert sha(f)==sha(out/'inputs'/f.name)
    stop=threading.Event()
    def worker(j):
        if stop.is_set(): return
        d=out/f"{j:03d}"
        if d.exists() and (d/"response.json").is_file(): return
        if d.exists():
            raise RuntimeError(f"Unresolved call {j}")
        for attempt in range(3):
            try:
                deepseek.complete(d,jobs[j]['messages'],LIMIT)
            except Exception as exc:
                print(j,type(exc).__name__,flush=True)
                if (d/"response.json").is_file():
                    return  # malformed or truncated visible completions get zero
                meta=read(d/"metadata.json")
                if meta.get("http_status") in (429,500,502,503,504) and attempt<2:
                    d.rename(out/f"retry-{j:03d}-{attempt}")
                    time.sleep(5*(attempt+1))
                    continue
                stop.set()
                raise
            if j%20==0:
                print(deepseek.now(),j,flush=True)
            return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(worker,range(len(jobs))))


def score(order,idx,results):
    def result(j):
        key='-'.join(f'{k:02d}' for k in sorted({idx} ^ {j})) or 'gold'
        return results[key]
    rank=next((i+1 for i,j in enumerate(order) if result(j)['exact']),0)
    chosen=next((j for j in order[:3] if not result(j)['visible']),None)
    return dict(one=int(rank==1),best3=int(rank>0 and rank<=3),
                replay=int(chosen is not None),accepted=int(chosen is not None and result(chosen)['exact']),
                hidden_pass=int(chosen is not None and not result(chosen)['hidden']))


def analyze(data,out,dest):
    jobs=verify(out,data)
    rows=[]
    for j,job in enumerate(jobs):
        d=out/f"{j:03d}"
        meta=read(d/"metadata.json")
        assert meta['sha256']==job['digest']==sha(d/"request.json")
        assert meta["http_status"]==200 and meta["model"]==deepseek.ALIAS
        assert meta['documented_mapping']==MAPPING and meta["mapping_verified_for_request_date"]
        try:
            ans=json.loads(read(d/"response.json")['content'])
            ids=ans['rank']
            assert type(ids) is list and len(ids)==3 and all(type(x) is int and 1<=x<=12 for x in ids)
            assert len(set(ids))==3 and meta['finish_reason']=='stop'
            ranks=[job['order'][x-1] for x in ids]
        except (json.JSONDecodeError,KeyError,AssertionError,TypeError):
            ranks=[]
        m=job['module']
        results=read(data/m/"results.json")
        i=int(job["case"])
        r=results[job['case']]
        dat=dict(call=j,module=m,site=i,arm=job['arm'],rep=job['rep'],valid=int(bool(ranks)),
                 terminal=int(r['terminal']),first=r['first'],state=r['state'],
                 ranks=' '.join(map(str,ranks)),**score(ranks,i,results),
                 fingerprint=meta['system_fingerprint'],ms=round(meta['elapsed_s']*1000))
        dat.update({k:v for k,v in meta['usage'].items() if type(v) is int})
        rows.append(dat)
    with dest.open("w") as fp:
        w=csv.DictWriter(fp,fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    for arm in ARMS:
        subset=[r for r in rows if r['arm']==arm]
        print(arm,len(subset),{k:sum(r[k] for r in subset) for k in ['valid','one','best3','accepted','total_tokens']})
    print(Counter(r['fingerprint'] for r in rows))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['freeze','collect','analyze'])
    parser.add_argument('data',type=Path)
    parser.add_argument('study',type=Path)
    parser.add_argument('--pricing',type=Path)
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--csv',type=Path)
    args=parser.parse_args()
    if args.action=='freeze':
        freeze(args.data,args.study,args.pricing)
    elif args.action=='collect':
        collect(args.study,args.data,args.workers)
    else:
        analyze(args.data,args.study,args.csv)
