#!/usr/bin/env python3
"""Replay structured divergence trees against the actual generated Ventus stack."""
import argparse
import csv
from pathlib import Path
import hashlib
import json
import random
import subprocess

HERE = Path(__file__).resolve().parent
FILES = ('branch_join_stack.sv','stack_mem_32x96.sv')
# op, reconvergence PC, deferred address, deferred mask, parent mask, executing PC, fault
RESET = (0,0,0,0,0,0,0)
IDLE = (3,0,0,0,0,0,0)


def join(pc):
    return (2,0,0,0,0,pc,0)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def bound(first_small):
    values = [0,0]
    for n in range(2,33):
        values.append(max(max(2+values[k],1+values[n-k])
                          for k in range(1,(n//2 if first_small else n-1)+1)))
    return values


def tree(n,style,seed):
    rng=random.Random(seed)
    result=[RESET,join(0x408)]
    next_node=0
    def visit(mask):
        nonlocal next_node
        if mask.bit_count()<2:
            return
        lanes=[i for i in range(32) if mask>>i&1]
        rng.shuffle(lanes)
        # Both subtrees are executed. Each child may diverge independently.
        size={'tight':1,'balanced':len(lanes)//2,'large':len(lanes)-1,
              'random':rng.randint(1,len(lanes)//2)}[style]
        first=sum(1<<i for i in lanes[:size])
        other=mask^first
        rpc=0x80002000+16*next_node
        next_node+=1
        result.append((1,rpc,rpc-8,other,mask,0,0))
        visit(first)
        result.extend([join(rpc+4),join(rpc)])
        visit(other)
        result.extend([join(rpc+4),join(rpc),join(rpc)])
    visit((1<<n)-1)
    return result+[IDLE]


def scenarios():
    for n in range(1,33):
        for style in ('tight','balanced','random'):
            for seed in (10086,711337):
                yield style,n,seed,-1,0,tree(n,style,seed)
    # Stimulus perturbations occur only on the DUT input. The independent
    # software expectation and original trace still describe the intended action.
    src=tree(32,'tight',10086)
    for pos,item in enumerate(src):
        if item[0]==1:
            for change in (1,2,3):
                trial=src.copy()
                trial[pos]=(*item[:-1],change)
                yield 'fault',32,10086,pos,change,trial
    # Deliberately outside the minority-first scheduling premise. Stop at a
    # small overflow, well below the 6-bit pointer wrap boundary.
    for n in (17,18):
        yield 'large',n,10086,-1,0,tree(n,'large',10086)


def stimuli(tasks):
    return ''.join(f'{k} {i} {op} {rpc:x} {addr:x} {m:x} {p:x} {pc:x} {fault}\n'
                   for k,t in enumerate(tasks) for i,(op,rpc,addr,m,p,pc,fault) in enumerate(t[-1]))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(out):
    tasks=list(scenarios())
    require((out/'stimuli.hex').read_text()==stimuli(tasks),'Stimulus mismatch')
    plan=json.loads((out/'plan.json').read_text())
    for name,value in plan['files'].items():
        require(digest(Path(name))==value,name)
    rows=iter(line.split()[1:] for line in (out/'simulation.log').read_text().splitlines() if line.startswith('row '))
    small,large=bound(True),bound(False)
    require(small[2:]==list(range(2,33)) and large[1:]==[2*i for i in range(32)],'Recurrence')
    summary=[]
    for k,(style,n,seed,pos,change,seq) in enumerate(tasks):
        stack=[]
        errors=[]
        peak=matches=misses=0
        expected_fault=None
        for idx,(op,rpc,alt,m,parent,pc,fault) in enumerate(seq):
            if not op:
                continue
            x=next(rows)
            tid,i,sp,wp,rp,empty,jump=map(int,x[:7])
            require((tid,i,sp)==(k,idx,len(stack)),(k,idx,x))
            valid=bool(stack and op==2 and pc==stack[-1][0])
            e=(empty!=(sp==0)) + 2*(jump!=valid) + 16*(op==1 and sp+2>32)
            e+=32*(wp!=sp)+64*(sp>0 and rp!=sp-1)
            if valid:
                matches+=1
                _,nextpc,mask,tag=stack.pop()
                e+=4*(x[7]!=f'{nextpc:08x}')+8*(x[8]!=f'{mask:08x}')
                if tag:
                    expected_fault=(idx,tag)
            elif op==2:
                misses+=1
            if op==1:
                require(m and m!=parent and m&~parent==0,(k,i))
                if style!='large':
                    require((parent^m).bit_count()<=m.bit_count(),(k,i))
                stack.extend([(rpc,rpc,parent,8 if fault==3 else 0),
                              (rpc,alt,m,{1:4,2:8}.get(fault,0))])
                peak=max(peak,len(stack))
            require(e==int(x[-1]),(k,i,x,e))
            if e:
                errors.append((idx,e))
        require(not stack and matches==2*(n-1) and misses==3*(n-1)+1,k)
        if style=='large':
            require(peak==large[n] and bool(errors)==(n==18),k)
            if errors:
                require(errors[0][1]==16 and any(e&2 for _,e in errors),errors)
        else:
            require(peak<=small[n] and (style!='tight' or peak==small[n]),k)
            require(errors==([expected_fault] if change else []),(k,errors,expected_fault))
        summary.append(dict(trace=k,style=style,lanes=n,seed=seed,fault=change,position=pos,peak=peak,
                            matches=matches,misses=misses,checks=len(seq)-1,errors=len(errors),
                            first_index=errors[0][0] if errors else -1,first_type=errors[0][1] if errors else 0))
    require(next(rows,None) is None,'Unexpected trailing records')
    return summary


def main(args):
    out=args.out.resolve()
    if not args.verify:
        out.mkdir()
        dirs=[args.models.resolve()/stem/'build/generated/gvm/verilog-out'
              for stem in ('sim-verilator','sim-verilator-nocache')]
        files=[d/f for d in dirs for f in FILES]
        for f in FILES:
            require(digest(dirs[0]/f)==digest(dirs[1]/f),'Models changed, audit separately')
        tasks=list(scenarios())
        (out/'stimuli.hex').write_text(stimuli(tasks))
        cmd=['iverilog','-g2012','-DSYNTHESIS','-s','tb','-o','sim',HERE/'testbench.sv',*files[:2]]
        plan=dict(commands=[cmd,['vvp','sim']],files={str(f):digest(f) for f in
                    [*files,HERE/'testbench.sv',Path(__file__).resolve(),out/'stimuli.hex']},
                  versions={t:subprocess.check_output([t,'-V'],stderr=subprocess.STDOUT,text=True).splitlines()[0]
                            for t in ('iverilog','vvp')})
        (out/'plan.json').write_text(json.dumps(plan,default=str,indent=2))
        for name,cmd in zip(('compile','simulation'),plan['commands']):
            with (out/(name+'.log')).open('x') as log:
                subprocess.run(cmd,cwd=out,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=45)
    results=audit(out)
    if not args.verify:
        with (out/'results.csv').open('x',newline='') as f:
            w=csv.DictWriter(f,fieldnames=results[0])
            w.writeheader()
            w.writerows(results)
    with (out/'results.csv').open(newline='') as f:
        require(list(csv.DictReader(f))==[{k:str(v) for k,v in r.items()} for r in results],'Results changed')
    for kind in ('tight','balanced','random','fault','large'):
        subset=[r for r in results if r['style']==kind]
        print(kind,len(subset),max(r['peak'] for r in subset),
              {key:sum(r[key] for r in subset) for key in ('matches','misses','checks','errors')})
    print(results[-1])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--models',type=Path)
    p.add_argument('--out',required=True,type=Path)
    p.add_argument('--verify',action='store_true')
    main(p.parse_args())
