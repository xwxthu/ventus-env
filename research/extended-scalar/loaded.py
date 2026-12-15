#!/usr/bin/env python3
"""Sample only the simulator processes in a running four-way local regression."""
import argparse
import datetime
import json
from pathlib import Path
import re
from build import sha

GROUPS = ("nocache-rtl", "nocache-gvm", "withcache-rtl", "withcache-gvm")


def sample(base):
    for path in sorted((base / "logs").glob("*/*.log")):
        with path.open("rb") as stream:
            match = re.search(rb"^REP_CWD: ([^\n]*)", stream.read(65536), re.M)
        if not match:
            continue
        directory = Path(match[1].decode())
        if not directory.is_dir():
            continue
        pid = int(directory.name.rsplit("_", 2)[1])
        try:
            child_pids = (Path("/proc") / str(pid) / "task" / str(pid) / "children").read_text().split()
            for child in child_pids:
                proc = Path("/proc") / child
                if (proc / "cwd").resolve() != directory.resolve():
                    continue
                libs = sorted({line.split()[-1] for line in (proc / "maps").read_text().splitlines()
                               if "libVentus" in line or "libgvmref" in line})
                if any("libVentus" in lib for lib in libs):
                    yield dict(log=path.relative_to(base).as_posix(), worker=pid, pid=int(child), cwd=str(directory),
                               loaded={name:sha(Path(name)) for name in libs})
        except (ProcessLookupError, FileNotFoundError):
            continue  # Job ended after its log header was read.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    root = parser.parse_args().root.resolve()
    rows = {name:list(sample(root / name)) for name in GROUPS}
    print(json.dumps(dict(time=datetime.datetime.now().astimezone().isoformat(), source=sha(Path(__file__)),
                          samples=rows), indent=2))
    if not all(rows.values()):
        raise SystemExit("Sample during overlapping execution of all four configurations.")


if __name__ == "__main__":
    main()
