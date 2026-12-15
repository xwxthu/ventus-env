#!/usr/bin/env python3
"""Capture an actual simulator/library mapping for each active R15 configuration."""
import argparse
import datetime
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "extended-scalar"))
from loaded import GROUPS, sample


def monitor(root):
    remaining = set(GROUPS)
    while remaining:
        for group in sorted(remaining):
            path = root / group
            if not (path / "logs").exists():
                if (root / f"{group}.exit").is_file():
                    raise RuntimeError(f"No job observed for {group}")
                continue
            event = next(sample(path), None)
            if event is None:
                if (root / f"{group}.exit").is_file():
                    raise RuntimeError(f"No matching process in {group}")
                continue
            event["time"] = datetime.datetime.now().astimezone().isoformat()
            with (root / f"{group}.loaded.json").open("x") as fp:
                json.dump(event, fp, indent=2)
            print(group, event["log"], flush=True)
            remaining.remove(group)
        if remaining:
            time.sleep(12)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("matrix", type=Path)
    monitor(p.parse_args().matrix.resolve())
