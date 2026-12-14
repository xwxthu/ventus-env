"""Verify the frozen ScalarALU choices without feedback to generation or ranking."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
import json
from pathlib import Path
import re
import subprocess

from alu import SITES, VISIBLE, hidden, replay, sim, reference
from campaign import read, response
from deepseek import save
from edits import extra, generate, select
from harness import sha
from judge import check_module, MITER
from search import BUDGETS, PRIOR, manifest, sampling
from trial import patch, packet, wire


def require(v, why):
    if not v:
        raise ValueError(why)


def digest(p):
    return sha(p.read_bytes())


def validate(root, exp):
    lock = manifest(exp)
    cal = read(exp/'calibration.json')
    require(sampling(cal) == lock['choices'] and lock['budgets'] == list(BUDGETS), "Sampling")
    selection = read(exp/'selection.json')
    require(selection['drivers'] == lock['drivers'], "Frozen scripts")
    require(set(extra()).isdisjoint(hidden()) and set(extra()).isdisjoint(VISIBLE), "Probe overlap")
    require(len(extra()) == len(set(extra())) == 640 and len(hidden()) == 8192, "Vector count")
    original = (root/'clean/dut.sv').read_text()
    require(sha(original.encode()) == cal['source'], "Unmodified design")
    rows, models, keys = [], [], set()
    for folder, subset, cases, info in [(root,'retro',SITES,read(root/'trial.json')),
                                        (exp,'new',lock['choices'],lock)]:
        jobs = {(v['case'],v['arm']): k for k,v in info['tasks'].items()}
        require(len(jobs)==len(info['tasks']), "Duplicate task")
        for case, pos in cases.items():
            line = pos[0] if subset=='retro' else cal['edits'][pos]['line']
            src = (folder/case/'dut.sv').read_text()
            require([i for i,(a,b) in enumerate(zip(src.splitlines(), original.splitlines(), strict=True),1)
                     if a!=b] == [line], case)
            if subset=='new':
                require(src == patch(original,cal['edits'][pos]),case)
            rel = f"{subset}/{case}.json"
            require(digest(exp/rel)==selection["screens"][rel],rel)
            pool = read(exp/rel)
            require(pool['source']==sha(src.encode()) and pool['edits']==list(generate(src)),case)
            require(set(pool['probe'])=={str(i) for i,v in enumerate(pool['visible']) if v==-1},case)
            require(pool['first']==read(folder/case/'replay.json')['bad'][0]-4,case)
            for method in ('none',*PRIOR):
                answer={}
                def add(kind,budget,tests,edited):
                    key=sha(edited.encode()) if edited else ''
                    if key:
                        require(digest(exp/'selected'/key)==key,key)
                        keys.add(key)
                    rows.append(dict(subset=subset,case=case,method=method,mode=kind,budget=budget,probes=tests,candidate=key))
                if method!='none':
                    job=jobs[case,method]
                    base=folder/job/('1/model' if subset=='retro' else 'model')
                    m=read(base/'metadata.json')
                    require(m['sha256']==digest(base/'request.json')==wire(packet(folder/case,method))==info['tasks'][job]['sha'],job)
                    require(m['mapping_verified_for_request_date'] and m['documented_mapping']==info['mapping'] and
                            m['model']==m['requested']=='deepseek-flash' and m['http_status']==200,job)
                    answer=response(base) or {}
                    models.append(dict(subset=subset,case=case,method=method,job=job,answer=digest(base/'response.json'),
                                       line=answer.get('line'),tokens=m['usage']['total_tokens']))
                    try:
                        direct=patch(src,answer)
                    except ValueError:
                        direct=None
                    add("direct",1,1,direct)
                for probe in (False,True):
                    for budget in BUDGETS:
                        idx,cost=select(pool,answer,budget,probe)
                        add('extra' if probe else 'visible',budget,cost,patch(src,pool['edits'][idx]) if idx is not None else None)
    require(selection['models']==models and selection['results']==rows and len(rows)==624, "Changed choices")
    require(keys=={p.name for p in (exp/'selected').iterdir()}, "Unexpected file")
    return rows, keys, original


def compute(root,exp,out,keys,original):
    out.mkdir(mode=0o700)
    save(out/'freeze.json',dict(selected=digest(exp/'selection.json'),driver=digest(Path(__file__)),
                                inputs=sha(json.dumps(hidden()).encode()),sources=sorted(keys)))
    ref=sim(out/'ref',original,hidden())
    for (f,x,y),row in zip(hidden(),ref,strict=True):
        if f in {op[0] for op in VISIBLE}:
            require(int(row[0],16)==reference(f,x,y),'Reference mismatch')
    controls={p.name:(p/'dut.sv').read_text() for p in exp.glob("N[0-9][0-9]")}
    controls['clean']=original
    cases={k:(exp/'selected'/k).read_text() for k in keys}
    def check(item):
        name,src=item
        wd=out/name
        wd.mkdir()
        try:
            replay(root,wd/'visible',src)
        except (ValueError,subprocess.CalledProcessError) as exc:
            # No candidate is silently discarded. Compilation and four-state failures stay in the record.
            if isinstance(exc,subprocess.CalledProcessError) and exc.cmd[0]!='iverilog':
                raise
            save(wd/'failed.json',dict(error=str(exc)))
            return
        check_module(wd/'independent',src,original,ref)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(check,{**controls,**cases}.items()))


def outputs(d):
    return [line.split()[:2] for line in (d/'values.log').read_text().splitlines() if re.match('^[0-9a-fxz]{8} ',line)]


def audit(root,exp,out,keys,original):
    lock=read(out/'freeze.json')
    require(lock==dict(selected=digest(exp/'selection.json'),driver=digest(Path(__file__)),
                       inputs=sha(json.dumps(hidden()).encode()),sources=sorted(keys)), 'Selection or evaluator changed')
    ref=outputs(out/'ref')
    require(len(ref)==8192 and (out/'ref/dut.sv').read_text()==original,'Reference')
    judged={}
    for name in sorted(keys|{'clean'}|set(read(exp/'manifest.json')['choices'])):
        wd=out/name
        if (wd/'failed.json').exists():
            require(name in keys,'Invalid control')
            judged[name]=dict(compiled=False,visible=False,held=False,proof=False,exact=False,diffs='')
            continue
        d=wd/'independent'
        expected=original if name=='clean' else ((exp/'selected'/name) if name in keys else (exp/name/'dut.sv')).read_text()
        require((wd/'visible/dut.sv').read_text()==(d/'dut.sv').read_text()==expected,name)
        require((d/'gold.sv').read_text()==original and (d/'proof.ys').read_text()==MITER,name)
        r=read(wd/'visible/replay.json')
        cov=read(wd/'visible/coverage.jsonl')['totals']
        visible=not r['bad']
        require(cov['compared']==14 and cov['failed']==len(r['bad']),name)
        require(visible==((wd/'visible/dispatch.hex').read_bytes()==(root/'clean/dispatch.hex').read_bytes()),name)
        pred=outputs(d)
        diffs=sum(a!=b for a,b in zip(pred,ref,strict=True))
        log=(d/'proof.log').read_text()
        proof='SAT proof finished - no model found: SUCCESS!' in log
        require(proof!=('SAT proof finished - model found: FAIL!' in log),name)
        j=read(d/'judgment.json')
        require(j['diffs']==diffs and j['equivalent']==proof and j['tests']==8192,name)
        require(not proof or (visible and diffs==0),name)
        if name not in keys:
            require(visible==proof==(diffs==0)==(name=='clean'),name)
        judged[name]=dict(compiled=True,visible=visible,held=diffs==0,proof=proof,exact=expected==original,diffs=diffs)
    return judged


def report(rows,judged):
    groups=defaultdict(list)
    for r in rows:
        r.update(judged.get(r['candidate'],dict(compiled=False,visible=False,held=False,proof=False,exact=False,diffs='')))
        if r['mode']!='direct' and r['candidate']:
            require(r['visible'],r)
        groups[r['subset'],r['method'],r['mode'],r['budget']].append(r)
    results=[]
    for (subset,method,kind,budget),items in groups.items():
        require(len(items)==12,items)
        totals={k:sum(bool(r[k]) for r in items) for k in ('candidate','compiled','visible','held','proof','exact')}
        results.append(dict(subset=subset,method=method,mode=kind,budget=budget,**totals,
                            solved=[r['case'] for r in items if r['proof']],tested=sum(r['probes'] for r in items)))
    return results


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('source','experiment','out'):
        p.add_argument(key,type=lambda path:Path(path).resolve())
    p.add_argument('--verify',action='store_true')
    a=p.parse_args()
    rows,keys,original=validate(a.source,a.experiment)
    if not a.verify:
        compute(a.source,a.experiment,a.out,keys,original)
    results=report(rows,audit(a.source,a.experiment,a.out,keys,original))
    if not a.verify:
        save(a.out/'summary.json',results)
        save(a.out/'scores.json',rows)
        with (a.out/'scores.csv').open('x',newline='') as fp:
            w=csv.DictWriter(fp,fieldnames=rows[0])
            w.writeheader()
            w.writerows(rows)
    require(rows==read(a.out/'scores.json') and results==read(a.out/'summary.json'), 'Evaluation changed')
    print(f'{len(keys)} distinct selected designs, {len(rows)} paired results.')
    for result in results:
        if result['budget'] in (1,128,4096) and result['subset']=='new':
            print(result)
