"""Four-state cross-check of the archived Verilator trajectory with Icarus 12."""
from pathlib import Path
import argparse
import shutil
import subprocess
import re
from experiment import assess


def translate(src):
    # Icarus lacks automatic local lifetimes. Temporaries inside the one
    # posedge block are assigned on every encounter before their use.
    code=src.read_text()
    assert code.count('always @(posedge clock)')==1
    pair=r'(\s*)automatic logic aSign = ([^;]+);[^\n]*\n\s*automatic logic dSign = ([^;]+);'
    code,n=re.subn(pair,r'\1logic aSign, dSign;\n      aSign = \2;\n      dSign = \3;',code)
    assert n==1
    assert not re.search(r'automatic logic[^;\n]+=',code)
    return code.replace('automatic logic','logic')


def run(base,out):
    out.mkdir()
    for name in ['stimuli.txt','bench.sv']:
        shutil.copyfile(base/name,out/name)
    (out/'IntDivMod.sv').write_text(translate(base/'IntDivMod.sv'))
    with (out/'simulation.log').open('w') as log:
        for cmd in (['iverilog','-g2012','-s','tb','-o','iv','IntDivMod.sv','bench.sv'],['vvp','iv']):
            subprocess.run(cmd,cwd=out,stdout=log,stderr=subprocess.STDOUT,check=True)
    (out/'iv').unlink()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('base',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--verify',action='store_true')
    p.add_argument('--csv',required=True,type=Path)
    args=p.parse_args()
    if not args.verify: run(args.base,args.out)
    v=(args.base/'result.txt').read_text().splitlines()
    i=(args.out/'result.txt').read_text().splitlines()
    assert v[1:]==i[1:]
    assert v[0]==i[0] or 'x' in i[0].lower()
    assert translate(args.base/'IntDivMod.sv')==(args.out/'IntDivMod.sv').read_text()
    assess(args.out,args.csv)
