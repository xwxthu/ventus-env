"""Controlled counter and overflow-path changes on private R13 module copies."""
from pathlib import Path
import argparse
import difflib
import json
import re
from experiment import assess,run
from four_state import run as simulate_four_state
from concurrent.futures import ThreadPoolExecutor

VARIANTS={'pre_only':(6,5,False),'reg_only':(5,6,False),
          'width':(6,6,False),'overflow':(5,5,True),'both':(6,6,True)}


def adapt(src,pre,reg,fix):
    # Chisel operation widths are explicit here to avoid Verilog propagating
    # the destination width back to the addition implicitly.
    count=0
    out=[]
    for line in src.splitlines():
        s=line.split('//')[0].strip()
        if s.startswith("cnt <= _zeroQReg_T"):
            assert "dLez - aLez + 5'h1" in s
            expr=f"{pre}'(dLez) - {pre}'(aLez) + {pre}'h1"
            line=line.replace("dLez - aLez + 5'h1",f"{reg}'({pre}'({expr}))")
            count+=1
        if reg==6 and ('cnt' in s):
            line=line.replace("[4:0]","[5:0]").replace("5'h0","6'h0").replace("5'h1","6'h1")
            if s.startswith("cnt = _RANDOM"):
                line=line.replace('[21:17]','[22:17]')
        if fix and '_io_out_bits_r_T ? rawAReg' in line:
            line=line.replace("_io_out_bits_r_T ? rawAReg : 32'h0","overflowReg ? 32'h0 : rawAReg")
            count+=1
        out.append(line)
    assert count==1+fix
    return '\n'.join(out)+'\n'


def one(name):
    folder=dest/name
    src=original.read_text()
    modified=adapt(src,*VARIANTS[name])
    if not opts.verify:
        folder.mkdir()
        (folder/'variation.sv').write_text(modified)
        (folder/'changes.diff').write_text(''.join(difflib.unified_diff(
            src.splitlines(True),modified.splitlines(True),fromfile='original',tofile=name)))
        run(folder/'variation.sv',folder/'verilator')
        simulate_four_state(folder/'verilator',folder/'icarus')
    assert (folder/'verilator/IntDivMod.sv').read_text()==modified
    count={}
    for sim in ('icarus','verilator'):
        with (report/(name+'-'+sim+'.json')).open('w') as info:
            assess(folder/sim,report/(name+'-'+sim+'.csv'),stream=info)
        count[sim]=json.loads((report/(name+'-'+sim+'.json')).read_text())['by_output']
    return name,count


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('original',type=Path)
    p.add_argument('dest',type=Path)
    p.add_argument('report',type=Path)
    p.add_argument('--verify',action='store_true')
    opts=p.parse_args()
    original,dest,report=opts.original,opts.dest,opts.report
    if not opts.verify:
        dest.mkdir()
    report.mkdir()
    with ThreadPoolExecutor(max_workers=3) as pool:
        values=dict(pool.map(one,VARIANTS))
    print(json.dumps(values,indent=2))
