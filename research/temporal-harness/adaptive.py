"""Prospective test of model selection only on tied one-cycle repairs."""
from pathlib import Path
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import csv
from functools import cache
import hashlib
import itertools
import json
import random
import threading
import time
from study import MAPPING,deepseek,read,dump,sha,HERE
from modules import R,S,SPECS,WIDTH,step,change,stimulus
from transition import tag,extend

SEED=6024217
LIMIT=128
METHODS=('full','short')
PROMPT='''Choose the single most likely one-site fix of the public SystemVerilog implementation below. Exactly one site was changed. IDs denote alternative single edits with 1-based line and column. The observation is the first differing transition, obtained from a reset run. State is the same immediately before that edge. A reset observation tests only the next state. The listed alternatives can include ties on the observation. Return exactly one JSON object {"id": number} with one integer ID from the given list. No explanation.'''


def experiments(data,m):
    path=data/m
    src=(path/'gold/dut.sv').read_text()
    edits=extend(m,src)
    n=1<<WIDTH[m]
    qmax=16 if m==S else 8
    legal=[0,1,3,7,15] if m==S else list(range(8))
    v=stimulus(m)[0]
    @cache
    def table(ids):
        p=path/tag(ids)
        assert (p/'dut.sv').read_text()==change(src,edits,ids)
        result=[]
        for l in (p/'raw.txt').read_text().splitlines()[len(v):]:
            if l.startswith('../tb.sv'): continue
            x,y,q,*_,z=(int(k,16) for k in l.split())
            assert n*q+x==len(result)
            result.append((y,z))
        assert len(result)==n*qmax
        return result
    @cache
    def exact(ids):
        lut=table(ids)
        return all(lut[q*n+x]==step(m,x,q) for q in legal for x in range(n))
    rng=random.Random(SEED)
    tests=[[rng.randrange(n//2)+(n//2 if t==31 else 0) for t in range(64)] for _ in range(16)]
    menu_rng=random.Random(SEED+1)
    for i in range(12,24):
        fault=change(src,edits,[i])
        options=[]
        for k,(p,a,b) in enumerate(edits):
            if i==k: a,b=b,a
            if p>edits[i][0]: p+=len(edits[i][2])-len(edits[i][1])
            ids=tuple(sorted({i}^{k}))
            assert fault[p:p+len(a)]==a and fault[:p]+b+fault[p+len(a):]==change(src,edits,ids)
            options.append((k,p,ids,f"L{fault[:p].count(chr(10))+1} C{p-fault.rfind(chr(10),0,p)} {a} -> {b}"))
        for rep,xs in enumerate(tests):
            condition=None
            q=0
            for t,x in enumerate([n//2]+xs):
                observed=table((i,))[q*n+x]
                expected=step(m,x,q)
                if (observed!=expected if t else observed[1]!=expected[1]):
                    condition=(q,x,t,observed,expected)
                    break
                q=expected[1]
            identity=f'{m}-{i:02d}-{rep:02d}'
            if not condition:
                yield dict(key=identity,inputs=xs),[]
                continue
            q,x,t,observed,expected=condition
            if t:
                detail=f'x={hex(x)} q={hex(q)} observed (y,next)={observed} expected (y,next)={expected} (pairs in decimal)'
            else:
                detail=f'Initial synchronous reset, observed next state {observed[1]}, expected {expected[1]}'
            def matches(opt):
                result=table(opt[2])[q*n+x]
                return result==expected if t else result[1]==expected[1]
            ordered=sorted(options,key=lambda item:item[1])
            perm=ordered.copy()
            menu_rng.shuffle(perm)
            tied=list(filter(matches,ordered))
            assert tied
            info=dict(key=identity,inputs=xs,edge=t-1,source=ordered[0][0],
                      eligible=[o[0] for o in tied],exact=[o[0] for o in ordered if exact(o[2])])
            assert info['exact']==[i]
            code='\n'.join(f'{j:2d} {line}' for j,line in enumerate(fault.splitlines(),1))
            jobs=[]
            for mode in METHODS:
                menu=perm if mode=='full' else list(filter(matches,perm))
                if len(menu)==1: continue
                text='\n'.join([SPECS[m],code,detail]+[f'{j}. {o[-1]}' for j,o in enumerate(menu,1)])
                messages=[{'role':'system','content':PROMPT},{'role':'user','content':text}]
                jobs.append(dict(key=identity,mode=mode,order=[o[0] for o in menu],messages=messages,
                                 digest=hashlib.sha256(deepseek.payload(messages,LIMIT)).hexdigest()))
            yield info,jobs


def make(data):
    info={}
    jobs=[]
    for m in (S,R):
        for item,requests in experiments(data,m):
            info[item.pop('key')]=item
            jobs+=requests
    random.Random(SEED+2).shuffle(jobs)
    return dict(seed=SEED,version=MAPPING,info=info,jobs=jobs,
        sources={p.name:sha(p) for p in [HERE/k for k in ('adaptive.py','transition.py','study.py','modules.py','bench.py','adaptive.md')]+[Path(deepseek.__file__)]})


def collect(out,jobs):
    deepseek.MAPPING=MAPPING
    stop=threading.Event()
    def one(j):
        if stop.is_set(): return
        path=out/f"{j:04d}"
        if path.exists() and (path/'response.json').exists(): return
        assert deepseek.now()[:10]==MAPPING['checked_utc']
        for attempt in range(3):
            try:
                deepseek.complete(path,jobs[j]['messages'],LIMIT)
            except Exception:
                if (path/'response.json').exists(): return
                code=read(path/'metadata.json').get('http_status')
                if code in (429,500,502,503,504) and attempt<2:
                    path.rename(out/f'retry-{j}-{attempt}')
                    time.sleep(5*(attempt+1))
                    continue
                stop.set()
                raise
            if j%50==0:
                print(deepseek.now(),j,flush=True)
            return
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one,range(len(jobs))))


def analyze(out,plan,dest):
    responses={}
    usages={}
    fps=Counter()
    for j,job in enumerate(plan['jobs']):
        d=out/f'{j:04d}'
        meta=read(d/'metadata.json')
        assert meta['sha256']==sha(d/'request.json')==job['digest']
        assert meta['http_status']==200 and meta['documented_mapping']==MAPPING
        assert meta['model']==deepseek.ALIAS and meta['mapping_verified_for_request_date']
        fps[meta['system_fingerprint']]+=1
        try:
            k=json.loads(read(d/'response.json')['content'])['id']
            assert type(k)==int and 1<=k<=len(job['order']) and meta['finish_reason']=='stop'
            choice=job['order'][k-1]
        except (json.JSONDecodeError,KeyError,TypeError,AssertionError):
            choice=-1
        responses[job['key'],job['mode']]=choice
        group=usages.setdefault(job['mode'],Counter())
        group['calls']+=1
        group['invalid']+=int(choice<0)
        group.update({k:v for k,v in meta['usage'].items() if type(v)==int})
    rows=[]
    for k,item in plan['info'].items():
        if 'edge' not in item: continue
        options=item['eligible']
        answer=item['exact'][0]
        first=responses[k,'full']
        short=options[0] if len(options)==1 else responses[k,'short']
        rows.append(dict(key=k,edge=item['edge'],size=len(options),source=int(item['source']==answer),
                         filtered=int(options[0]==answer),uniform=1/len(options),
                         full=int(first==answer),short=int(short==answer),sole=int(len(options)==1)))
    with dest.open('w') as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    print(usages,fps)
    for m in (S,R,''):
        sub=[r for r in rows if r['key'].startswith(m)]
        print(m or 'all',len(sub),{k:sum(r[k] for r in sub) for k in
               ('source','filtered','uniform','full','short','sole')},Counter((r['full'],r['short']) for r in sub))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['freeze','collect','analyze'])
    p.add_argument('data',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--csv',type=Path)
    args=p.parse_args()
    plan=make(args.data)
    out=args.out
    if args.action=='freeze':
        out.mkdir()
        dump(out/'plan.json',plan)
        dump(out/'freeze.json',dict(sha=sha(out/'plan.json'),time=deepseek.now()))
        print(len(plan['jobs']),sha(out/'plan.json'))
    else:
        assert sha(out/'plan.json')==read(out/'freeze.json')['sha'] and read(out/'plan.json')==plan
        if args.action=='collect':
            collect(out,plan['jobs'])
        else:
            analyze(out,plan,args.csv)
