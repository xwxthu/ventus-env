"""Aggregate paired runtime ratios and show all repetitions, including reversals."""
import argparse
import csv
from itertools import permutations
import json
from math import prod
from statistics import median
from collections import defaultdict
from pathlib import Path

def summarize(p):
    with p.open() as f:
        raw=list(csv.DictReader(f))
    groups=defaultdict(lambda:defaultdict(dict))
    for r in raw:
        groups[r['cache']+'/'+r['case']][r['block']][r['variant']]=r
    assert len(groups)==10 and len(raw)==180
    result={}
    for key,g in sorted(groups.items()):
        assert len(g)==6
        assert set(tuple(sorted(b,key=lambda k:b[k]['position'])) for b in g.values())==set(permutations(['rtl','r12','r13']))
        assert all(b['r12']['cycles']==b['r13']['cycles'] for b in g.values())
        result[key]={}
        for field in ['execute_s','cpu_s','total_s','peak_kib','cycles']:
            a={k:[float(b[k][field]) for b in g.values()] for k in ('rtl','r12','r13')}
            pairs={k:[x/y for x,y in zip(a['r13'],a[k])] for k in ('rtl','r12')}
            result[key][field]=dict(medians={k:median(v) for k,v in a.items()},
               ratios=pairs,center={k:median(v) for k,v in pairs.items()},
               ranges={k:[min(v),max(v)] for k,v in pairs.items()})
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('input',type=Path)
    args=parser.parse_args()
    print(json.dumps(summarize(args.input),indent=2))
