"""Post hoc controls: exact expectation for random ordering and one interface-level test."""
import argparse
from math import comb
from pathlib import Path

from campaign import read
from alu import hidden, VISIBLE, sim
from deepseek import save
from edits import extra
from evaluate_search import digest, require, validate
from search import BUDGETS
from trial import patch
from harness import sha

# Code 9 selects input 1 in Ventus ScalarALU. This distinct input is not in the held-out set.
COPY = (9,0x12142F07,0xB83A17D2)


def random_first(m,k,s,b):
    """Expected success under a uniformly shuffled list, stopped at the first of k survivors."""
    require(0 <= s <= k <= m and b >= 0,(m,k,s,b))
    if not k:
        return 0.0
    b=min(m,b)
    return (1-comb(m-k,b)/comb(m,b))*s/k


def run(root,exp,out,verify):
    validate(root,exp)
    require(COPY not in set(hidden()+extra()+VISIBLE),COPY)
    domain=read(exp/'domain/result.json')
    items=[x for x in domain['items'] if x['subset']=='new']
    plan=dict(probe=COPY,expected=COPY[1],driver=digest(Path(__file__)),
              original_selection=digest(exp/'selection.json'),domain=digest(exp/'domain/result.json'))
    if not verify:
        out.mkdir()
        save(out/'plan.json',plan)
    else:
        require(read(out/'plan.json')=={**plan,'probe':list(COPY)},'Plan changed')
    by_case={}
    for case in sorted({x['case'] for x in items}):
        src=(exp/case/'dut.sv').read_text()
        pool=read(exp/'new'/f'{case}.json')
        group=[x for x in items if x['case']==case]
        indices=sorted(int(k) for k,bad in pool['probe'].items() if bad==-1)
        require([x['edit_index'] for x in group]==indices,case)
        retained=[]
        for r in group:
            design=patch(src,pool['edits'][r['edit_index']])
            require(sha(design.encode())==r['digest'],r)
            wd=out/(case+'-'+str(r['edit_index']))
            if not verify:
                sim(wd,design,[COPY])
            require((wd/'dut.sv').read_text()==design and (wd/'input.hex').read_text()=="09 12142f07 b83a17d2\n",wd)
            values=[s.split()[0] for s in (wd/'values.log').read_text().splitlines() if len(s.split())==8 and len(s.split()[0])==8]
            require(len(values)==1,wd)
            if int(values[0],16)==COPY[1]:
                retained.append(r)
        m,k,s=len(pool['edits']),len(indices),sum(r['full_equivalent'] for r in group)
        by_case[case]=dict(population=m,survivors=k,valid=s,copy_pass=len(retained),
                           first_valid=bool(retained and retained[0]['full_equivalent']),
                           random={str(b):random_first(m,k,s,b) for b in BUDGETS})
    stats=dict(by_case=by_case,random={str(b):sum(r['random'][str(b)] for r in by_case.values()) for b in BUDGETS},
               selected=sum(r['first_valid'] for r in by_case.values()))
    if not verify:
        save(out/'summary.json',stats)
    require(read(out/'summary.json')==stats,"Report mismatch")
    print('Expected tasks solved by uniformly random order',stats['random'])
    print('Post hoc copy control, first selected by source order',stats['selected'])


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run without -O')
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('source','experiment','out'):
        p.add_argument(name,type=lambda path:Path(path).resolve())
    p.add_argument('--verify',action='store_true')
    a=p.parse_args()
    run(a.source,a.experiment,a.out,a.verify)
