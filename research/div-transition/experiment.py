"""Independent clocked 32-bit quotient and remainder tests on generated IntDivMod."""
import argparse
import csv
import hashlib
import json
import random
import shutil
import subprocess
from collections import Counter
from pathlib import Path

L=1<<31
M=2*L-1
HERE=Path(__file__).resolve().parent


def cases():
    # The same overflow follows a small dividend and a nonzero quotient; test
    # a first operation after reset before warming any non-reset registers.
    for a,d,s in [(-L,-1,1),(1,2,0),(-L,-1,1),(5,2,0),(-L,-1,1),
            (-1,1,0),(L,1,0),(L-1,1,0),(-L,1,1),(-1,2,0),(0,0,1),
            (1,0,0),(-1,0,1),(-L,0,1),(0,2,1),(-L,-1,1),(2,1,1),(-L,-1,1)]:
        yield 'prefix',a&M,d&M,s
    edges=sorted({((1<<k)+j)&M for k in range(33) for j in (-1,0,1)}|{(-1-(1<<k))&M for k in range(32)})
    for s in (0,1):
        for a in edges:
            for d in edges:
                yield 'grid',a,d,s
    # Force every bit of a full-width quotient to vary in the long iteration case.
    rng=random.Random(817291)
    for _ in range(2048):
        yield 'long',rng.getrandbits(31)|L,1,0
    for _ in range(16384):
        yield 'random',rng.getrandbits(32),rng.getrandbits(32),rng.randrange(2)
    for s in (0,1):
        for i in range(256):
            d=rng.randrange(2,L)
            yield 'history',rng.randrange(d) if i%2==0 else d+rng.randrange(L),d,s
            yield 'overflow',L,M,1


def inputs():
    rng=random.Random(13411)
    return [(g,a,d,s,(rng.randrange(1,6) if j%4==1 else 0)) for j,(g,a,d,s) in enumerate(cases())]


def word(x,s):
    return x-2*L if s and x>=L else x


def reference(a,d,s):
    x,y=word(a,s),word(d,s)
    if y==0: return M,a
    if x==-L and y==-1: return L,0
    q=abs(x)//abs(y)
    if (x<0)!=(y<0): q=-q
    r=x-y*q
    assert abs(r)<abs(y) and (r==0 or (r<0)==(x<0))
    return q&M,r&M


def run(src,out):
    out.mkdir()
    shutil.copyfile(src,out/'IntDivMod.sv')
    shutil.copyfile(HERE/'bench.sv',out/'bench.sv')
    (out/'stimuli.txt').write_text(''.join(f'{a:08x} {d:08x} {s} {h}\n' for _,a,d,s,h in inputs()))
    with (out/'simulation.log').open('w') as log:
        for cmd in (['verilator','--binary','--timing','-Wno-fatal','-j','4','--top-module','tb','IntDivMod.sv','bench.sv'],['obj_dir/Vtb']):
            subprocess.run(cmd,cwd=out,stdout=log,stderr=subprocess.STDOUT,check=True)



def assess(out,records,stream=None):
    vectors=inputs()
    stats=Counter()
    causes=Counter()
    rows=[]
    zero=None
    assert (out/'stimuli.txt').read_text()==''.join(f'{a:08x} {d:08x} {s} {h}\n' for _,a,d,s,h in vectors)
    for i,(vector,line) in enumerate(zip(vectors,(out/'result.txt').read_text().splitlines(),strict=True)):
        g,a,d,s,h=vector
        j,cycles,actual_q,actual_r=line.split()
        assert i==int(j) and 1<=int(cycles)<=40
        q,r=reference(a,d,s)
        overflow=(s and a==L and d==M)
        x,y=abs(word(a,s)),abs(word(d,s))
        reason='ordinary'
        if overflow:
            reason='overflow_after_'+str(zero)
        elif d==0:
            reason='zero_divisor'
        else:
            zero=int(x<y)
            if x>=L and y==1: reason='width32'
        stats[g]+=1
        stats['count']+=1
        stats['blocked']+=h
        stats['signed']+=s
        stats[reason+'_total']+=1
        for name,ref,actual in [('q',q,actual_q),('r',r,actual_r)]:
            if actual!=f'{ref:08x}':
                stats[name+'_wrong']+=1
                causes[name+'_'+reason]+=1
        if actual_q!=f'{q:08x}' or actual_r!=f'{r:08x}':
            stats['mismatches']+=1
            rows.append([i,g,f'{a:08x}',f'{d:08x}',s,h,cycles,reason,f'{q:08x}',actual_q,f'{r:08x}',actual_r])
    assert f"responses {len(vectors)} " in (out/'simulation.log').read_text()
    assert f"backpressure {stats['blocked']}" in (out/'simulation.log').read_text()
    with records.open('w') as f:
        w=csv.writer(f)
        w.writerow('index group a d signed blocked latency class ref_q q ref_r r'.split())
        w.writerows(rows)
    print(json.dumps(dict(counts=stats,by_output=causes,sha256={
          name:hashlib.sha256((out/name).read_bytes()).hexdigest() for name in
          ['IntDivMod.sv','stimuli.txt','result.txt','cycles.txt','bench.sv']}),indent=2,sort_keys=True),file=stream)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('out',type=Path)
    p.add_argument('--rtl',type=Path)
    p.add_argument('--csv',required=True,type=Path)
    a=p.parse_args()
    if a.rtl: run(a.rtl,a.out)
    assess(a.out,a.csv)
