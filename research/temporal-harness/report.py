"""Paired site-level summaries, transfer to one-step ranking and workload counts."""
from pathlib import Path
from collections import Counter,defaultdict
from statistics import mean,median
import argparse
import csv
import itertools
import json
import math
from modules import NAMES,S,R
from study import ARMS


def read(path):
    with path.open() as f:
        return [{k:int(v) if v.lstrip('-').isdecimal() else v for k,v in r.items()} for r in csv.DictReader(f)]


def arms(rows):
    report={}
    for a in ARMS:
        rr=[r for r in rows if r['arm']==a]
        matched={(r['module'],r['site'],r['rep']):r for r in rr}
        n=sum(1 for (m,s,j),r in matched.items() if j==0 and r['one']==matched[m,s,1]['one']==1)
        report[a]=dict(count=len(rr),both=n,only_one=sum(r['one'] for r in rr)-2*n,
            **{key:sum(r[key] for r in rr) for key in ['one','best3','accepted','valid','total_tokens']},
            reps=[sum(r['one'] for r in rr if r['rep']==i) for i in (0,1)],
            modules={m:[sum(r[k] for r in rr if r['module']==m) for k in ('one','best3')] for m in NAMES})
    return report


def paired(rows):
    # Keep both menu orders in the same block. Exact paired sign-flip sensitivity.
    report={}
    for a,b in zip(ARMS[:-1],ARMS[1:]):
        for key in ('one','accepted'):
            groups=defaultdict(list)
            for r in rows:
                if r['arm'] in (a,b) and (b!='state' or r['module'] in (S,R)):
                    groups[r['module'],r['site']].append(r[key]*(1 if r['arm']==b else -1))
            assert all(len(g)==4 for g in groups.values())
            ds=[sum(g) for g in groups.values()]
            weights={0:1}
            for diff in ds:
                alt=Counter()
                for value,count in weights.items():
                    alt[value+diff]+=count
                    alt[value-diff]+=count
                weights=alt
            p=sum(cnt for x,cnt in weights.items() if abs(x)>=abs(sum(ds)))/(2**len(ds))
            report[f'{b}-{a}_{key}']=dict(sites=len(ds),change=sum(ds),win=sum(x>0 for x in ds),
                   loss=sum(x<0 for x in ds),tie=ds.count(0),sensitivity=p)
    return report


def rank(rows,transitions):
    # Rerank the original twelve-site menus offline. Use the same single-step
    # shortlist for both orders, completed in lexical position order.
    lookup={(r['module'],r['site']):r for r in transitions if r['site']<12}
    out={}
    for arm in ARMS:
        totals=Counter()
        for r in rows:
            if r['module'] not in (S,R) or r['arm']!=arm: continue
            t=lookup[r['module'],r['site']]
            opts=[int(x) for x in str(t['aligned_options']).split() if int(x)<12]
            assert r['site'] in opts
            model=list(map(int,r['ranks'].split()))
            ranked=[x for x in model if x in opts]+[x for x in opts if x not in model]
            totals.update(n=1,model=r['one'],source=int(opts[0]==r['site']),random=1/len(opts),
                 with_model=int(ranked[0]==r['site']),single=int(len(opts)==1))
        out[arm]=totals
    return out


def steps(data):
    report={}
    for m in (S,R):
        rr=[r for r in data if r['site']>=12 and r['module']==m]
        obs=[r for r in rr if r['output']!=-2]
        assert len(rr)==384 and all(r['exact']==1 for r in obs)
        n=len(obs)
        assert len({r['site'] for r in obs})==12
        def calc(rows):
            return {k:sum(r[k] for r in rows) for k in ['output_kept','aligned_kept','source_first','output_first',
                         'aligned_first','source_top3','output_top3','aligned_top3']}
        report[m]=dict(n=n,untriggered=len(rr)-n,avg_size=mean(r['aligned_size'] for r in obs),
           single=sum(r['aligned_size']==1 for r in obs),
           reset=sum(r['state']==-1 for r in obs),
           no_reset=calc([r for r in obs if r['state']!=-1]),
           ahead=sum(-1<=r['state']<r['output'] for r in obs),
           expected=sum(1/r['aligned_size'] for r in obs),
           **calc(obs))
    return report


def summarize(screen,rows,data):
    assert len(rows)==432 and len(data)==792
    assert all(r['accepted']==r['best3']==r['hidden_pass']==r['replay'] for r in rows)
    for m in NAMES:
        results=json.loads((screen/m/'results.json').read_bytes())
        assert len(results)==79
        assert all(r['visible']>0 and not r['exact'] for k,r in results.items() if k!='gold')
    qty={k:sum(r[k] for r in rows) for k in ('prompt_tokens','prompt_cache_hit_tokens',
                 'prompt_cache_miss_tokens','completion_tokens','total_tokens')}
    qty['price_cny']=(qty['prompt_cache_hit_tokens']*.04+qty['prompt_cache_miss_tokens']*2+
                     qty['completion_tokens']*8)/1e6
    return dict(usage=qty,arms=arms(rows),paired=paired(rows),steps=steps(data),rerank=rank(rows,data),
                terminal=sum(r['terminal'] for r in rows if r['arm']=='last' and not r['rep']),
                cost_by_module={k:sum(r['total_tokens'] for r in rows if r['module']==k) for k in NAMES})


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('screen',type=Path)
    p.add_argument('responses',type=Path)
    p.add_argument('transition',type=Path)
    args=p.parse_args()
    print(json.dumps(summarize(args.screen,read(args.responses),read(args.transition)),indent=2))
