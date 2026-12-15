"""Repeat all 60 blocks in two waves of at most six concurrent CPU groups."""
from pathlib import Path
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import run

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('archive',type=Path)
    p.add_argument('--csv',type=Path,required=True)
    args=p.parse_args()
    dest=args.archive.resolve()
    assert not dest.exists()
    folder=Path(tempfile.mkdtemp(prefix="ventus-cost-",dir="/dev/shm"))
    run.out=folder/'memory'
    print(run.out,flush=True)
    run.build=run.REPO.parents[1]/'experiments/build-logs'
    run.ref=run.build/'ref-R5-20261212-194737/install'
    old=run.run_group
    # Groups sharing a permit run in sequence, never on top of one another.
    # Cache modes of each repetition share a permit.
    pools=[run.multiprocessing.get_context('fork').Lock() for _ in range(6)]
    def serial(tasks):
        with pools[tasks[0][1]['block']]:
            old(tasks)
    run.run_group=serial
    run.launch(False)
    run.dump(run.out/'repeat.json',dict(max_groups=6,storage='tmpfs',script=run.sha(Path(__file__))))
    shutil.copytree(run.out,dest)
    run.out=dest
    rows=run.verify()
    with args.csv.open("x") as f:
        w=run.csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print('verified',len(rows))
    shutil.rmtree(folder)
