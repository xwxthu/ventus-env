"""Compile generated RTL. Compare visible traces, held-out traces and exact functions."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
import argparse
import json
import re
import subprocess
import shutil
import hashlib
from modules import I,J,S,R,NAMES,SIGNALS,STATE,WIDTH,sites,change,step,stimulus


def dump(p,d):
    p.write_text(json.dumps(d,indent=2,sort_keys=True,ensure_ascii=False)+"\n")


def bench(m):
    signals = SIGNALS[m].split()
    w = WIDTH[m]
    init = f"x={1<<(w-1)}; #1; clk=1; #1; clk=0;" if m in (R,S) else ""
    ports = {I:"x[42:11], x[10:7], x[6:0], y",
             J:"x[57:8], x[7:0], y[50:1], y[0]",
             S:"clk, x[2], x[1], x[0], y[1], y[0]",
             R:"clk, x[9], x[1], x[2], x[3], x[4], x[5], x[6], x[7], x[8], x[0], y[3], y[2:0]"}
    poke = f"if (q>=0) {STATE[m]}=q;" if m in (S,R) else ""
    return f"""module tb;
 reg clk=0;
 reg [{w-1}:0] x;
 wire [{ {I:32,J:51,S:2,R:4}[m]-1}:0] y;
 integer fd,q,n;
 {m} dut({ports[m]});
 initial begin
  fd=$fopen("../stimuli.txt","r");
  while (!$feof(fd)) begin
   n=$fscanf(fd,"%d %h\\n",q,x);
   if(n!=2) $fatal(1,"stimulus");
   if(q==-2) begin {init} end
   else begin
     {poke}
     #1;
     $write("%h %h %h{' %h'*len(signals)} ",x,y,{STATE[m]},{','.join('dut.'+s for s in signals)});
     clk=1; #1; clk=0;
     $display("%h",{STATE[m]});
   end
  end
  $finish;
 end
endmodule
"""


def make(m, raw, base):
    folder = base/m
    folder.mkdir()
    shutil.copy2(raw,folder/"original.sv")
    src = re.sub(r'//.*','',raw.read_text().split('module '+m+'(',1)[1])
    src = re.sub(r'  \x60ifdef ENABLE_INITIAL_REG_.*?(?=  assign io_)','',src,flags=re.S)
    src = 'module '+m+'('+re.sub(r'[ \t]+\n','\n',src).rstrip()+'\n'
    assert chr(96) not in src
    edits = sites(m,src)
    dump(folder/"sites.json",edits)
    (folder/"tb.sv").write_text(bench(m))
    v,h = stimulus(m)
    states = {I:[],J:[],S:[0,1,3,7,15],R:list(range(8))}[m]
    vectors = [(q,x) for q in states for x in range(1<<WIDTH[m])]
    rows = [(-2,0)]+[(-1,x) for x in v]+[(-2,0)]+[(-1,x) for x in h]+vectors
    (folder/"stimuli.txt").write_text(''.join(f"{q} {x:x}\n" for q,x in rows))
    expected = []
    for q,x in rows:
        if q==-2:
            state = 7 if m==R else 0
            continue
        if q>=0:
            state=q
        y,nxt=step(m,x,state)
        expected.append([x,y,state,nxt])
        state=nxt
    dump(folder/"expected.json",expected)
    def run(ids):
        tag = '-'.join(f'{i:02d}' for i in ids) or "gold"
        path = folder/tag
        path.mkdir()
        (path/"dut.sv").write_text(change(src,edits,ids))
        with (path/"compile.log").open("w") as log:
            subprocess.run(["iverilog","-g2012","-s","tb","-o","test","dut.sv","../tb.sv"],
                            cwd=path,stdout=log,stderr=subprocess.STDOUT,check=True)
        with (path/"trace.txt").open("w") as out:
            subprocess.run(["vvp","test"],cwd=path,stdout=out,check=True)
        (path/"test").unlink()
        obs=[[int(k,16) for k in l.split()] for l in (path/"trace.txt").read_text().splitlines() if not l.startswith("../tb.sv")]
        bad,drift=[],[]
        for t,((x,y,s,nxt),o) in enumerate(zip(expected,obs,strict=True)):
            assert x==o[0]
            if o[1]!=y: bad.append(t)
            if s!=o[2] or nxt!=o[-1]: drift.append(t)
        a,b=len(v),len(v)+len(h)
        if not ids:
            assert not bad and not drift,(m,bad[:3],drift[:3])
        if len(ids)<2:
            vis=[dict(t=t,x=hex(o[0]),actual=hex(o[1]),expected=hex(expected[t][1]),
                  state=[hex(o[2]),hex(o[-1])],ref_state=[hex(expected[t][2]),hex(expected[t][-1])],
                  signals=dict(zip(SIGNALS[m].split(),map(hex,o[3:-1]),strict=True))) for t,o in enumerate(obs[:a])]
            dump(path/"visible.json",vis)
        if m in (I,J) and ids:
            script = (f"read_verilog -sv ../gold/dut.sv; rename {m} original; "
                      f"read_verilog -sv dut.sv; miter -equiv -flatten -make_assert original {m} check; "
                      "hierarchy -top check; opt; sat -prove-asserts -show-inputs -show-outputs")
            (path/"check.ys").write_text(script+"\n")
            with (path/"proof.log").open("w") as out:
                subprocess.run(["yosys","-Q","-s","check.ys"],cwd=path,stdout=out,stderr=subprocess.STDOUT,check=True)
            txt=(path/"proof.log").read_text()
            exact="no model found: SUCCESS!" in txt
            assert exact ^ ("model found: FAIL!" in txt)
        else:
            exact=not any(t>=b for t in bad+drift)
        visible=[t for t in bad if t<a]
        state_error=[t for t in drift if t<a]
        if exact:
            assert not bad and not drift
        return tag,dict(first=min(visible,default=None),state=min(state_error,default=None),
                        terminal=a-1 in bad,visible=len(visible),hidden=sum(a<=t<b for t in bad),
                        exact=exact)
    results=dict([run(())])
    with ThreadPoolExecutor(max_workers=8) as pool:
        for n in (1,2):
            results.update(pool.map(run,combinations(range(len(edits)),n)))
    dump(folder/"results.json",results)
    print(m,len(v),len(h),len(vectors),[(tag,r["first"],r["state"]) for tag,r in results.items() if len(tag)==2],flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("rtl",type=Path)
    p.add_argument("out",type=Path)
    args=p.parse_args()
    args.out.mkdir(parents=True)
    dump(args.out/"tools.json",{exe:hashlib.sha256(Path(shutil.which(exe)).read_bytes()).hexdigest()
                                 for exe in ("iverilog","vvp","yosys")})
    for name in NAMES:
        make(name,args.rtl/(name+".sv"),args.out)
