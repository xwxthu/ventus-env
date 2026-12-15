"""Post hoc control for using another independent transition instead of an LLM."""
from pathlib import Path
from functools import cache
from collections import Counter
import argparse
import csv
import itertools
from transition import tag
from modules import S,R,step,stimulus,WIDTH
from study import read

def analyze(data,study,results):
    plan=read(study/'plan.json')
    with results.open() as f:
        rows={r['key']:r for r in csv.DictReader(f)}
    @cache
    def load(m,ids):
        raw=(data/m/tag(ids)/'raw.txt').read_text().splitlines()[len(stimulus(m)[0]):]
        lut={}
        for l in raw:
            if l.startswith('../tb.sv'): continue
            x,y,q,*_,z=[int(k,16) for k in l.split()]
            lut[q,x]=y,z
        return lut
    for key,a in plan['info'].items():
        if 'edge' not in a: continue
        m,i,_=key.split('-')
        start=list(a['eligible'])
        menu={j:load(m,tuple(sorted({j}^{int(i)}))) for j in start}
        legal=[0,1,3,7,15] if m==S else list(range(8))
        n=1<<WIDTH[m]
        def split(candidates,q,x):
            groups=Counter(menu[j][q,x] for j in candidates)
            return max(groups.values()),sum(k*k for k in groups.values()),q,x
        def query(candidates,q,x):
            y=step(m,x,q)
            return [j for j in candidates if menu[j][q,x]==y]
        def check(candidates):
            return int(len(candidates)==1 and candidates==a['exact'])
        fixed=start[:]
        active=start[:]
        fixed_calls=fixed_evals=active_evals=0
        q=0
        # A competing control scans every provided transition from reset.
        for t,x in enumerate([n//2]+a['inputs']):
            if len(fixed)==1: break
            if t!=a['edge']+1:
                fixed_evals+=len(fixed)
                fixed_calls+=1
                if t==0:  # No assumption about output before the initial reset edge
                    fixed=[j for j in fixed if menu[j][q,x][1]==step(m,x,q)[1]]
                else:
                    fixed=query(fixed,q,x)
            q=step(m,x,q)[1]
        path=[]
        first=[]
        while len(active)>1:
            active_evals+=len(legal)*n*len(active)
            worst,_,q,x=min(split(active,q,x) for q,x in itertools.product(legal,range(n)))
            if worst==len(active): break
            active=query(active,q,x)
            if not path: first=active[:]
            path.append((q,x,len(active)))
        if not path: first=start
        assert check(active) and set(a['exact'])<=set(fixed)
        yield dict(key=key,size=len(start),model_pass=int(rows[key]['short']),
                   fixed_single=check(fixed),fixed_calls=fixed_calls,fixed_evals=fixed_evals,active_evals=active_evals,
                   active_calls=len(path),first_single=check(first),active_single=check(active),path=path)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('tables',type=Path)
    p.add_argument('study',type=Path)
    p.add_argument('results',type=Path)
    p.add_argument('--csv',type=Path,required=True)
    a=p.parse_args()
    rs=list(analyze(a.tables,a.study,a.results))
    with a.csv.open('w') as f:
        w=csv.DictWriter(f,fieldnames=rs[0])
        w.writeheader()
        w.writerows(rs)
    for m in (S,R,''):
        sub=[r for r in rs if r['key'].startswith(m)]
        print(m or 'all',len(sub),{k:sum(r[k] for r in sub) for k in
                ('fixed_single','fixed_calls','fixed_evals','active_evals','first_single','active_single','active_calls')},
                Counter(r['active_calls'] for r in sub))
    print(next(r for r in rs if r['key']=='ShiftBoard-19-10'))
