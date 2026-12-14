#!/usr/bin/env python3
"""Paired end-to-end latency experiment on two physical Ventus backends."""
import argparse
import csv
import json
import os
import random
import re
import resource
import struct
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from instrument import HERE, MODES, REPO, REV, digest, execute, link, one
from run import loaded

STORE = HERE.parent / 'store'
LENGTHS = (1,4,16,64)
SHAPES = ("chain", "interleaved", "load")
SEEDS = (10086,711337)
INPUT = struct.pack("<32I",128,*range(1,32))
POLICIES = ("stock","anchor","gate","advance")


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, default=str)+"\n")


def grid(pilot):
    for backend in MODES:
        for shape in SHAPES:
            for n in ((4,) if pilot else LENGTHS):
                for seed in (SEEDS[:1] if pilot else SEEDS):
                    for policy in POLICIES:
                        sites = [0] if policy == 'stock' else sorted({0,1,(n+1)//2,n})
                        for site in sites:
                            yield (backend,shape,n,seed,policy,site)


def files(out, trial):
    backend,shape,n,seed,policy,site = trial
    return out/backend/f"{shape}-{n}"/str(seed)/f"{policy}-{site}"


def observed(log, name, extra=""):
    rows = re.findall(r'@(\d+) FRONTIER '+name+r' id=(\d+)'+extra,log)
    data = {int(row[1]):(int(row[0]), *map(int,row[2:])) for row in rows}
    check(len(rows)==len(data),name)
    return data


def inspect(out, trial, plan):
    backend,shape,n,seed,policy,site = trial
    wd = files(out, trial)
    command = json.loads((wd/'command.json').read_text())
    check((wd/'exit').read_text().strip() == "0", wd)
    check(command["VENTUS_BACKEND"] == backend and command["VENTUS_VERILATOR_SEED"] == str(seed),wd)
    check(int(command["FRONTIER_MODE"]) == POLICIES.index(policy)-1, wd)
    stride = 1+int(shape=="interleaved")
    ids = [7+stride*i for i in range(n)]
    target = ids[site-1] if site else 0
    check(int(command["FRONTIER_ID"]) == target, wd)
    libs = plan["required"]+[plan["models"][backend][int(policy!='stock')]]
    loaded(wd, list(map(Path,libs)))
    check(digest(wd/'kernel.riscv')==plan['kernels'][f"{shape}-{n}"],wd)
    check((wd/'input.bin').read_bytes()==INPUT,wd)
    check((wd/'result.bin').read_bytes()==INPUT+struct.pack("<32I",*range(n,n+32)),wd)
    log = (wd/'sim.log').read_text()
    raw = json.loads((wd/'metrics.jsonl').read_text())
    t = raw["totals"]
    tracked = 11+n*stride
    check(raw["backend"]==backend and raw["event"]=="finish" and raw["drain_completed"]==1,wd)
    check(t["tracked"]==t["retired"]==raw["ref_executed"]==raw["pc_checks"]==tracked,wd)
    check(t["compared"]==t["pics"]==tracked-1 and t["skipped"]==1,wd)
    check(t["rgis"]==6+n*(stride-1+int(policy=="gate")), (wd,t))
    check(raw["vreg_compared_lanes"]==32*(n+4),wd)
    check(t["failed"]==raw["vreg_failed_lanes"]==bool(site) and t["passed"]==tracked-1-bool(site),wd)
    check(not any(raw[k] for k in ("pc_mismatches","drain_pending","fp_repair_calls","no_warp","duplicate_dispatch")),wd)
    check(not any(t[k] for k in ("pending","unretired","unknown","discarded_pending","discarded_unretired")),wd)
    errors = [line for line in log.splitlines() if re.search(r"GVM (ERROR|WARN|INTERNAL error)",line)]
    check(len(errors)==bool(site),(wd,errors[:2]))
    retire = re.findall(r'@(\d+) GVM retire: .*?dispatch_id: (\d+), pc: 0x(\w+), insn: 0x(\w+)',log)
    check([int(d) for _,d,_,_ in retire]==list(range(1,tracked+1)),wd)
    check(all(int(pc,16)==0x80000000+4*(int(d)-1) for _,d,pc,_ in retire),wd)
    check([int(d) for _,d,_,word in retire if word=='0210b0d7']==ids,wd)
    trace = [(int(d),pc,word) for _,d,pc,word in retire]
    summary = dict(backend=backend,shape=shape,n=n,seed=seed,policy=policy,site=site,
                   batches=raw['retire_batches'],compared=t['compared'],failed=t['failed'],
                   lag='',max_lag='',peak='',sha256=digest(wd/'sim.log'))
    times = {int(d):int(stamp) for stamp,d,_,_ in retire}
    if policy=='stock':
        check("FRONTIER " not in log,wd)
        return summary,[],trace,times
    dispatch = observed(log,'dispatch')
    write = observed(log,'write',r' raw=(\d+) value=(\d+)')
    result = observed(log,'result',r' status=(-?\d+)')
    check(sorted(dispatch)==sorted(write)==sorted(result)==ids,wd)
    events = []
    for i,d in enumerate(ids,1):
        a, = dispatch[d]
        w,raw_word,value = write[d]
        r = times[d]
        c,status = result[d]
        check(a<=min(w,r) and c==max(w,r),(wd,d,a,w,r,c))
        check(raw_word==11+i and value==(raw_word ^ (i==site)),(wd,d,write[d]))
        check(status==(-1 if i==site else 1),wd)
        if i==site:
            error = one(errors)
            check(f'@{c} GVM ERROR[VREG]' in error and f'dispatch_id {d},' in error and
                  f'vec_element_idx 11, DUT value: 0x{value:08x}, REF value: 0x{raw_word:08x}' in error,wd)
            summary['lag']=c-w
        events.append(dict(id=d,dispatch=a,write=w,reference=r,compare=c,status=status,lag=c-w))
    summary['max_lag']=max(e['lag'] for e in events)
    # Entries admitted but not yet compared, after processing a complete time step.
    summary['peak']=max(sum(v['dispatch']<=e['dispatch']<v['compare'] for v in events) for e in events)
    return summary,events,trace,times


def table(dest,rows,verify):
    if verify:
        with dest.open(newline='') as f:
            check(list(csv.DictReader(f))==[{k:str(v) for k,v in row.items()} for row in rows],dest)
    else:
        with dest.open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=rows[0].keys())
            w.writeheader()
            w.writerows(rows)


def audit(out,verify,pilot):
    plan=json.loads((out/'plan.json').read_text())
    check(plan["pilot"]==pilot and plan["core"]==REV, out)
    trials=list(grid(pilot))
    check(sorted(trials)==sorted(map(tuple,plan["order"])),out)
    for path, sha in plan['hashes'].items():
        check(digest(Path(path))==sha,path)
    rows,details,controls=[],[],{}
    for trial in trials:
        result,events,trace,times=inspect(out,trial,plan)
        key,policy,site=trial[:4],trial[4],trial[5]
        def equal(k,v):
            check(controls.setdefault((key,k),v)==v,(trial,k))
        equal('trace',trace)
        if policy in ('stock','anchor'):
            equal('stock timing',times)
        if policy!='stock':
            equal('hardware',[(e['dispatch'],e['write']) for e in events])
            equal(policy,[(e['reference'],e['compare']) for e in events])
            if site==0:
                details.extend(dict(backend=key[0],shape=key[1],n=key[2],seed=key[3],policy=policy,**e) for e in events)
        rows.append(result)
    table(out/'runs.csv',rows,verify)
    table(out/'events.csv',details,verify)
    print(f"Verified {len(rows)} runs, {sum(r['failed'] for r in rows)} directed mismatches, {len(details)} unperturbed observations.")


def run(args):
    out=args.out
    out.mkdir()
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    env={k:v for k,v in os.environ.items() if not k.startswith(('VENTUS_','GVM_','LD_','FRONTIER_'))}
    prefix,overlay,ref=args.prefix,args.overlay,args.ref
    env.update(VENTUS_INSTALL_PREFIX=str(prefix),LD_LIBRARY_PATH=str(prefix/'lib'),VENTUS_SPIKE_LOG='0')
    sources=[Path(__file__).resolve(),HERE/'instrument.py',HERE/'work.S',*(STORE/p for p in ['loader.cc','run.py','relink.py'])]
    required=[prefix/'lib/libventus_driver.so',prefix/'lib/libgvm_driver.so',ref/'lib/libgvmref.so']
    trials=list(grid(args.pilot))
    random.Random(20261214).shuffle(trials)
    plan=dict(start=datetime.now(timezone.utc).isoformat(),args=sys.argv,core=REV,pilot=args.pilot,
              order=trials,models={},required=required,hashes={},kernels={})
    save(out/'design.json',plan)
    def build(cmd,name):
        with (out/'commands.jsonl').open('a') as f:
            print(json.dumps(cmd,default=str),file=f)
        execute(cmd,out,env,name+'.log')
    build(['g++','-std=c++17','-O2','-I',prefix/'include',STORE/'loader.cc','-L',prefix/'lib','-lventus_driver','-ldl','-o','loader'],'loader')
    for shape,n in sorted({(t[1],t[2]) for t in trials}):
        name=f'{shape}-{n}'
        kernel=out/(name+'.riscv')
        build([prefix/'bin/clang','-target','riscv32','-mcpu=ventus-gpgpu','-nostdlib',f'-DN={n}',
               f'-DINTERLEAVE={int(shape=="interleaved")}',f'-DWAIT_LOAD={int(shape=="load")}',
               HERE/'work.S','-Wl,-T,'+str(prefix/'lib/ldscripts/ventus/elf32lriscv.ld'),'-o',kernel],name)
        build([prefix/'bin/llvm-objdump','-d','--mattr=+v,+zfinx',kernel],name+'.dump')
        plan['kernels'][name]=digest(kernel)
        sources.append(kernel)
    for backend,(_,variant) in MODES.items():
        base=out/backend
        base.mkdir()
        plan["hashes"].update(link(base,overlay,ref,backend,env))
        lib=f'libVentusGVM-{variant}.so'
        plan["models"][backend]=[overlay/'lib'/lib,base/lib]
        sources.append(overlay/'lib'/lib)
    plan["hashes"].update({str(p):digest(p) for p in [*sources,*required,out/'loader',prefix/'bin/clang']})
    save(out/'plan.json',plan)
    def perform(trial):
        backend,shape,n,seed,policy,site=trial
        wd=files(out,trial)
        wd.mkdir(parents=True)
        (wd/'kernel.riscv').symlink_to(out/f'{shape}-{n}.riscv')
        (wd/'input.bin').write_bytes(INPUT)
        base=overlay/'lib' if policy=='stock' else out/backend
        cfg=dict(VENTUS_BACKEND=backend,VENTUS_VERILATOR_SEED=str(seed),VENTUS_GVM_COVERAGE=str(wd/'metrics.jsonl'),
                 VENTUS_GVM_DRAIN='1',VENTUS_GVM_STORE='1',VENTUS_GVM_DISASM_CACHE='0',
                 FRONTIER_MODE=str(POLICIES.index(policy)-1),FRONTIER_ID=str(7+(site-1)*(1+(shape=='interleaved')) if site else 0),
                 LD_LIBRARY_PATH=os.pathsep.join(map(str,(base,ref/'lib',prefix/'lib'))))
        save(wd/'command.json',dict(cfg,argv=[out/'loader','80000010']))
        execute([out/'loader','80000010'],wd,dict(env,**cfg),'sim.log')
        (wd/'exit').write_text("0\n")
        print(wd.relative_to(out),flush=True)
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(perform,trials))
    audit(out,False,args.pilot)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',required=True,type=Path)
    p.add_argument('--verify',action='store_true')
    p.add_argument('--pilot',action='store_true')
    p.add_argument('--jobs',type=int,default=3)
    for name in ('prefix','overlay','ref'):
        p.add_argument('--'+name,type=lambda s: Path(s).resolve())
    args=p.parse_args()
    args.out=args.out.resolve()
    if args.verify:
        audit(args.out,True,args.pilot)
    else:
        run(args)
