"""Run the complete generated RTL and preserve every driven and sampled cycle."""
import argparse
import gzip
import subprocess
import tempfile
from pathlib import Path
from stimuli import PHASES, stimulus, schedule, stimulus_line


def generate(out,exe,phase):
    items=stimulus(phase)
    data="".join(stimulus_line(s) for s in schedule(phase,items)).encode()
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)
        (p/"inputs.txt").write_bytes(data)
        result=subprocess.run([str(exe.resolve())],cwd=p,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    (out/(phase+".in.gz")).write_bytes(gzip.compress(data,mtime=0,compresslevel=2))
    (out/(phase+".out.gz")).write_bytes(gzip.compress(result.stdout,mtime=0,compresslevel=2))
    assert not result.stderr and result.returncode==0,result.stderr[:500]
    assert result.stdout.count(b"ROW ")==data.count(b"\n")
    print(phase,len(items),data.count(b"\n"),flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder",type=Path)
    ap.add_argument("exe",type=Path)
    args=ap.parse_args()
    p=args.folder/"validation"
    p.mkdir()
    for phase in PHASES:
        generate(p,args.exe,phase)
