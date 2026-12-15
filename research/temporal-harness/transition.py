"""Test output-anchored and state-anchored one-cycle replay on fresh sites."""
import csv
import argparse
import itertools
import random
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path
from modules import S,R,WIDTH,change,sites,step,stimulus
from bench import bench,dump

SAMPLE_SEED=717063
REPEATS=32
LENGTH=64


def extend(m,src):
    old=sites(m,src)
    edits=old[:]
    def add(anchor,a,b,occ=0):
        p=src.index(anchor) if not occ else src.rindex(anchor)
        edits.append((p+anchor.index(a),a,b))
    if m==S:
        for j in range(4):
            add(f"taps_{j} <= 1'h0","1'h0","1'h1")
        add("io_left ^ io_right","io_left","taps_0")
        add("io_left ^ io_right","io_right","taps_3")
        add("io_left | taps_1","io_left","io_right")
        add("else if (_io_empty_T)","_io_empty_T","io_left")
        add("taps_0 <= _io_empty_T_1","_io_empty_T_1","io_left")
        add("taps_3 <= io_left &","io_left","io_right")
        add("io_left & taps_2","taps_2","taps_3")
        add("~(_io_empty_T ?","_io_empty_T","io_right")
    else:
        # Rotate-index mistakes at distinct request lines, in each copy.
        for j in range(6):
            for occ in (0,1):
                add("15'h0, io_in_7, io_in_6, io_in_5, io_in_4, io_in_3, io_in_2, io_in_1, io_in_0}"
                    if occ else "{io_in_7, io_in_6, io_in_5, io_in_4, io_in_3, io_in_2, io_in_1, io_in_0}",
                    f"io_in_{j}",f"io_in_{(j+2)%8}")
    assert len(edits)==24
    for (p,a,b),(q,_,_) in itertools.pairwise(sorted(edits)):
        assert p+len(a)<=q
    assert all(src[p:p+len(a)]==a for p,a,b in edits)
    return edits


def series(m):
    r=random.Random(SAMPLE_SEED)
    n=1<<(WIDTH[m]-1)
    return [[r.randrange(n)+(n if t==31 else 0) for t in range(LENGTH)] for _ in range(REPEATS)]


def tag(indices):
    return '-'.join(f"{i:02d}" for i in sorted(indices)) or "gold"


def table(m,base,src,edits):
    path=base/m
    path.mkdir()
    (path/'tb.sv').write_text(bench(m))
    dump(path/'sites.json',edits)
    v=stimulus(m)[0]
    n=1<<WIDTH[m]
    qmax=16 if m==S else 8
    # State forcing only for the one-step tables. Also freely clock one sequence.
    (path/'stimuli.txt').write_text('-2 0\n'+''.join(f'-1 {x:x}\n' for x in v)+
              ''.join(f'{q} {x:x}\n' for q in range(qmax) for x in range(n)))
    def calc(ids):
        out=path/tag(ids)
        out.mkdir()
        (out/'dut.sv').write_text(change(src,edits,ids))
        with (out/'compile.log').open('w') as fp:
            subprocess.run(['iverilog','-g2012','-s','tb','-o','tb','dut.sv','../tb.sv'],
                           cwd=out,stdout=fp,stderr=subprocess.STDOUT,check=True)
        with (out/'raw.txt').open('w') as fp:
            subprocess.run(['vvp','tb'],cwd=out,stdout=fp,check=True)
        (out/'tb').unlink()
    with ThreadPoolExecutor(max_workers=6) as pool:
        for k in range(3):
            list(pool.map(calc,itertools.combinations(range(24),k)))


def evaluate(m,base,src,edits):
    n=1<<WIDTH[m]
    qmax=16 if m==S else 8
    original=stimulus(m)[0]
    legal=[0,1,3,7,15] if m==S else list(range(8))
    order=sorted(range(24),key=lambda k:edits[k][0])
    @cache
    def load(ids):
        d=base/m/tag(ids)
        assert (d/'dut.sv').read_text()==change(src,edits,ids)
        rows=[]
        for line in (d/'raw.txt').read_text().splitlines():
            if not line.startswith('../tb.sv'):
                x,y,q,*_,q1=(int(k,16) for k in line.split())
                rows.append((x,y,q,q1))
        lut=rows[len(original):]
        assert len(lut)==qmax*n
        assert all((q*n+x)==j for j,(x,y,q,q1) in enumerate(lut))
        reset=lut[n//2][3]
        assert all(lut[q*n+n//2][3]==reset for q in range(qmax))
        prev=reset
        for j,x in enumerate(original):
            assert rows[j]==lut[prev*n+x]
            prev=rows[j][3]
        return [(y,q1) for x,y,q,q1 in lut]
    gold=load(())
    assert all(gold[q*n+x]==step(m,x,q) for q in legal for x in range(n))
    @cache
    def equiv(ids):
        lut=load(ids)
        return all(lut[q*n+x]==gold[q*n+x] for q in legal for x in range(n))
    def play(lut,inputs):
        q=lut[n//2][1]
        rows=[(n//2,0,0,q)]
        for x in inputs:
            y,nxt=lut[q*n+x]
            rows.append((x,q,y,nxt))
            q=nxt
        return rows
    for site in range(24):
        sequences=[original] if site<12 else series(m)
        menu={k:tuple(sorted({site}^{k})) for k in order}
        for rep,seq in enumerate(sequences):
            trace=play(load((site,)),seq)
            ref=play(gold,seq)
            # Time 0 in the lists denotes the reset edge, with no output compared.
            dy=next((t for t,r in enumerate(trace) if r[2]!=ref[t][2]),None)
            ds=next((t for t,r in enumerate(trace) if r[3]!=ref[t][3]),None)
            row=dict(module=m,site=site,rep=rep,output=-2 if dy is None else dy-1,
                     state=-2 if ds is None else ds-1)
            if dy is None:
                yield row
                continue
            anchor=min(t for t in (dy,ds) if t is not None)
            assert ref[anchor][:2]==trace[anchor][:2]
            for method,t in [('output',dy),('aligned',anchor)]:
                x,q=trace[t][:2]
                options=[]
                for k,edit in menu.items():
                    y,nxt=load(edit)[q*n+x]
                    if t and y!=ref[t][2]:
                        continue
                    if method=='aligned' and nxt!=ref[t][3]:
                        continue
                    options.append(k)
                row.update({method+'_kept':int(site in options),method+'_size':len(options),
                            method+'_options':' '.join(map(str,options))})
                if method=='aligned':
                    assert site in options
                # Failed screen falls back to all remaining alternatives after the shortlist.
                ranked=options+[k for k in order if k not in options]
                assert len(ranked)==24
                row[method+'_rank']=ranked.index(site)+1
                row[method+'_first']=int(equiv(menu[ranked[0]]))
                row[method+'_top3']=int(any(equiv(menu[k]) for k in ranked[:3]))
            row['source_rank']=order.index(site)+1
            row['source_first']=int(equiv(menu[order[0]]))
            row['source_top3']=int(any(equiv(menu[k]) for k in order[:3]))
            row['exact']=sum(equiv(e) for e in menu.values())
            yield row


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('screen',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--verify',action='store_true')
    p.add_argument('--csv',type=Path,required=True)
    args=p.parse_args()
    if not args.verify:
        args.out.mkdir()
    data=[]
    for name in (S,R):
        src=(args.screen/name/'gold/dut.sv').read_text()
        edits=extend(name,src)
        if not args.verify:
            table(name,args.out,src,edits)
        data.extend(evaluate(name,args.out,src,edits))
    with args.csv.open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    for m in (S,R):
        for new in (False,True):
            rows=[r for r in data if r['module']==m and (r['site']>=12)==new]
            obs=[r for r in rows if r['output']!=-2]
            print(m,'new' if new else 'old',len(rows),len(obs),Counter(r['exact'] for r in obs),
                  {k:sum(r[k] for r in obs) for k in ['output_kept','aligned_kept','source_first',
                  'output_first','aligned_first','source_top3','output_top3','aligned_top3']})
