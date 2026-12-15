"""Within-core, counterbalanced R12/R13/RTL timing using the standard runner."""
import argparse
import collections
import csv
import hashlib
import itertools
import json
import multiprocessing
import os
from pathlib import Path
import random
import resource
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]
sys.path.insert(0,str(HERE.parent/"scripts"))
import regression
from loads.endprg import CYCLES,ISSUED

CASES=('heartwall_1','vecadd_4096','nn_1024','gaussian_16','nw_80')
CACHE={'nocache':'no-cache','withcache':'with-cache'}
VARIANTS=('rtl','r12','r13')
SEED=10086


def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def dump(p,x):
    with p.open('x') as f:
        json.dump(x,f,indent=2)
        f.write('\n')


def library(cache,variant):
    tag='' if cache=='withcache' else 'nocache-'
    kind='rtl' if variant=='rtl' else 'gvm'
    sub=f'core-R12-{tag}{kind}-20261214' if variant!='r13' else 'scalar-r13-20261215'
    return build/sub/'overlay/lib'/f'libVentus{kind.upper()}-{cache}.so'


def design(smoke):
    jobs={}
    for cache in CACHE:
        for case in (['matadd'] if smoke else CASES):
            order=list(itertools.permutations(VARIANTS))
            random.Random(str(SEED)+cache+case).shuffle(order)
            for j,variants in enumerate(order[:1] if smoke else order):
                # Bind to ten physical cores on one socket, not their SMT siblings.
                pool=(j*2+list(CACHE).index(cache))%12
                base=64*(pool//6)+10*(pool%6)
                key=f"{cache}-{case}-{j}"
                jobs[key]=dict(cache=cache,case=case,block=j,cpus=list(range(base,base+10)),order=list(variants))
    return jobs


def worker(pair):
    label,job=pair
    os.sched_setaffinity(0,job['cpus'])
    assert sorted(os.sched_getaffinity(0))==job['cpus']
    case=job['case']
    cache=job['cache']
    i=cases.TEST_CASE_INDEX_BY_NAME[case]
    for variant in job['order']:
        directory=out/'logs'/label/variant
        directory.mkdir(parents=True)
        path=directory/f'{case}.jsonl'
        env=dict(os.environ,VENTUS_GVM_STORE='1',VENTUS_GVM_DRAIN='1',VENTUS_GVM_DISASM_CACHE='1',
                 VENTUS_VERILATOR_SEED=str(SEED))
        env.pop("VENTUS_GVM_COVERAGE",None)
        mode=('rtl-' if variant=='rtl' else 'gvm-')+CACHE[cache]
        if variant!='rtl':
            env['VENTUS_GVM_COVERAGE']=str(path)
        env["VENTUS_BACKEND"]=mode
        env['LD_LIBRARY_PATH']=os.pathsep.join((str(library(cache,variant).parent),str(ref/'lib'),os.environ['LD_LIBRARY_PATH']))
        backend=runner.BackendRunConfig(mode,label+'/'+variant,{i},1)
        spec=runner.TestJob(backend,i,cases.TEST_CASES[i],1,1,4.)
        start=regression.now()
        load=os.getloadavg()
        rc,tag=runner._run_single_rep(spec,env,dict(os.environ))
        end=regression.now()
        dump(directory/'run.json',dict(start=start,end=end,load=load,mode=mode,rc=rc,tag=tag,
             observed_cpus=sorted(os.sched_getaffinity(0)),library=str(library(cache,variant)),
             log=sha(path.with_suffix('.log')),coverage=sha(path) if path.is_file() else None))
        print(end,label,variant,rc,tag,flush=True)


def launch(smoke):
    global cases,runner
    out.mkdir(parents=True)
    _,cases,_=regression.load_runner(out)
    runner=sys.modules["ventus_regression_test.runner"]
    runner._active_pids={}
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    plan=design(smoke)
    files=[library(c,v) for c,v in itertools.product(CACHE,VARIANTS)]+[ref/'lib/libgvmref.so',
         Path(runner.__file__),Path(cases.__file__),Path(regression.__file__),Path(__file__)]
    install=Path(os.environ["VENTUS_INSTALL_PREFIX"])
    files.extend(install/'lib'/name for name in ('libgvm_driver.so','librtlsim_driver.so'))
    dump(out/'plan.json',dict(smoke=smoke,seed=SEED,command=sys.argv,jobs=plan,
         created=regression.now(),hashes={str(p.resolve()):sha(p) for p in files},
         cpu=subprocess.check_output(['lscpu','-p=CPU,CORE,SOCKET,NODE'],text=True)))
    # A single worker per CPU group, with a disjoint CPU set per group.
    procs=[]
    for cpus in sorted(set(tuple(job['cpus']) for job in plan.values())):
        tasks=[item for item in plan.items() if tuple(item[1]['cpus'])==cpus]
        proc=multiprocessing.get_context('fork').Process(target=run_group,args=(tasks,))
        proc.start()
        procs.append(proc)
    for proc in procs:
        proc.join()
    assert all(p.exitcode==0 for p in procs)


def run_group(tasks):
    for item in tasks:
        worker(item)


def verify():
    plan=json.loads((out/'plan.json').read_text())
    assert plan['jobs']==design(plan['smoke'])
    rows=[]
    for label,job in plan['jobs'].items():
        case=job['case']
        for pos,variant in enumerate(job['order']):
            directory=out/'logs'/label/variant
            meta=json.loads((directory/'run.json').read_text())
            assert meta['observed_cpus']==job['cpus'] and meta['tag']=='ok' and meta['rc']==0
            path=directory/f'{case}.log'
            stats=regression.parse(path)
            assert stats['sha256']==meta['log'] and stats['result']=='ok' and not stats['alarms']
            issued=cycles=0
            with path.open('rb') as f:
                for line in f:
                    if b"TESTCASE TOTAL" not in line:
                        continue
                    if m:=CYCLES.search(line): cycles=int(m[1])
                    if m:=ISSUED.search(line): issued=int(m[1])
            assert issued>0 and cycles>0
            compared=0
            if variant!='rtl':
                p=path.with_suffix('.jsonl')
                assert meta['coverage']==sha(p)
                entries=[json.loads(l) for l in p.read_text().splitlines()]
                for s in entries:
                    assert s['backend']==meta['mode'] and s['event'] in ('finish','process_exit')
                    t=s['totals']
                    assert s['disasm_cache'] and s['store_enabled'] and s['drain_enabled']
                    assert not any((s['store_failed'],s['store_protocol_errors'],s['pc_mismatches'],t['failed'],t['pending']))
                    assert t['tracked']==t['retired'] and t['passed']==t['compared']==t['pics']
                    assert s['drain_completed']==s['drain_started']==s['endprg']
                    compared+=t['compared']
                assert sum(s['dispatch_events'] for s in entries)==issued
            rows.append(dict(label=label,variant=variant,position=pos,case=case,cache=job['cache'],block=job['block'],
                             issued=issued,cycles=cycles,compared=compared,**{k:stats[k] for k in
                             ('cpu_s','execute_s','total_s','peak_kib','sha256')}))
        group={r['variant']:r for r in rows[-3:]}
        assert len({r['issued'] for r in rows[-3:]})==1
        assert group['r13']['cycles']==group['r12']['cycles']
        assert group['r13']['compared']-group['r12']['compared']==408*(case=='heartwall_1')
    return rows


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('out',type=Path)
    parser.add_argument('--smoke',action='store_true')
    parser.add_argument('--build',type=Path,default=REPO.parents[1]/'experiments/build-logs')
    parser.add_argument('--verify',action='store_true')
    parser.add_argument('--csv',type=Path)
    args=parser.parse_args()
    build=args.build.resolve()
    ref=build/'ref-R5-20261212-194737/install'
    out=args.out.resolve()
    if not args.verify:
        launch(args.smoke)
    rows=verify()
    if args.csv:
        with args.csv.open('w') as fp:
            w=csv.DictWriter(fp,fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    print('checked',len(rows))
