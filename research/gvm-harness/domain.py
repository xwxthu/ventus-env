"""Post hoc domain audit of all survivors. Never use these results for selection."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
import re
import json

from alu import VISIBLE, run
from campaign import read
from deepseek import save
from harness import sha
from judge import MITER
from trial import patch
from evaluate_search import validate, require, digest

CODES = sorted(f for f, _, _ in VISIBLE)
PROGRAM = MITER.split("sat -prove-asserts")[0] + "".join(
    f"sat -set in_io_func {f} -prove-asserts -show-inputs -show-outputs\n" for f in range(32))


def sources(root,exp):
    items, codes = [], {}
    for subset in ('retro','new'):
        for p in sorted((exp/subset).glob('*.json')):
            case = p.stem
            src = ((exp if subset=='new' else root)/case/'dut.sv').read_text()
            r = read(p)
            for i,bad in r['probe'].items():
                if bad != -1:
                    continue
                edit = r['edits'][int(i)]
                code = patch(src, edit)
                key = sha(code.encode())
                codes[key] = code
                items.append(dict(subset=subset,case=case,edit_index=int(i),digest=key))
    return items,codes


def cover(failures):
    """Smallest set of additional function codes separating distinguishable survivors."""
    unresolved = set(map(frozenset,failures))
    domain = sorted(set().union(*unresolved) - set(CODES))
    for length in range(len(domain)+1):
        for chosen in combinations(domain,length):
            if all(s.intersection(chosen) for s in unresolved):
                return list(chosen)
    raise ValueError("Missing counterexample")


def probe(args):
    root,exp,out = args.source,args.experiment,args.out
    _,_,gold = validate(root,exp)
    items,codes = sources(root,exp)
    plan = dict(visible=CODES,manifest=digest(exp/'selection.json'),driver=digest(Path(__file__)),items=items)
    if not args.verify:
        out.mkdir()
        save(out/'plan.json',plan)
        def test(key):
            d = out/key
            d.mkdir()
            (d/'gold.sv').write_text(gold)
            (d/'dut.sv').write_text(codes[key])
            (d/'proof.ys').write_text(PROGRAM)
            run(d,['yosys','-s','proof.ys'],'proof.log')
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(test,codes))
    require(read(out/'plan.json')==plan, "Changed inputs")
    by_hash = {}
    for key,code in codes.items():
        d = out/key
        require((d/'gold.sv').read_text()==gold and (d/'dut.sv').read_text()==code and
                (d/'proof.ys').read_text()==PROGRAM,key)
        log=(d/'proof.log').read_text()
        outcomes=re.findall(r'SAT proof finished - (no model found: SUCCESS!|model found: FAIL!)',log)
        require(len(outcomes)==32,key)
        failed=[f for f,r in enumerate(outcomes) if 'FAIL!' in r]
        witnesses=[int(f) for f in re.findall(r'\\in_io_func\s+(\d+)\s+[\da-f]+\s+[01]{5}',log)]
        require(failed==witnesses,(failed,witnesses))
        by_hash[key]=failed
    for item in items:
        item['failed_codes']=by_hash[item['digest']]
        item['visible_equivalent']=not set(CODES).intersection(item['failed_codes'])
        item['full_equivalent']=not item['failed_codes']
    stats={}
    for subset in ('retro','new'):
        group=[v for v in items if v['subset']==subset]
        cases=sorted({v['case'] for v in group})
        require(len(cases)==12,subset)
        stats[subset] = dict(total=len(group),visible=sum(v['visible_equivalent'] for v in group),
            full=sum(v['full_equivalent'] for v in group),
            extra_codes=cover([v['failed_codes'] for v in group if v['visible_equivalent'] and not v['full_equivalent']]),
            per_case={c:[sum(1 for i in group if i['case']==c and rule(i))
                         for rule in (lambda i:True,lambda i:i['visible_equivalent'],lambda i:i['full_equivalent'])]
                      for c in cases})
    report=dict(designs=len(codes),proofs=len(codes)*32,stats=stats,items=items)
    if not args.verify:
        save(out/'result.json',report)
    require(read(out/'result.json')==report,"Evidence mismatch")
    print(json.dumps(stats,indent=2))


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError("Run without -O")
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('source','experiment','out'):
        p.add_argument(arg,type=lambda x: Path(x).resolve())
    p.add_argument('--verify',action='store_true')
    probe(p.parse_args())
