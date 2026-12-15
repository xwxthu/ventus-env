"""Select previously unused double-fault pairs, then run the same first-feedback screen."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from time import perf_counter
import shutil

from contracts import MAPS
from design import check, checkpoint, schedule, screen, seed
from hardware import digest, read, store


def new_cases(k, data):
    rng = Random(seed(k)+1000)
    expected = data["expected"]
    outputs = data["outputs"]
    bad = [{j for j, (v, y) in enumerate(zip(row, expected)) if v != y} for row in outputs]
    exclude = {tuple(t["faults"]) for t in data["tasks"] if len(t["faults"]) == 2}
    remain = [i for i, pair in enumerate(data["pairs"]) if tuple(pair) not in exclude]
    rng.shuffle(remain)
    tasks = []
    for index in remain:
        i, j = data["pairs"][index]
        joint = data["joint"][index]
        a = [t for t in sorted(bad[i]-bad[j]) if joint[t] == outputs[i][t]]
        b = [t for t in sorted(bad[j]-bad[i]) if joint[t] == outputs[j][t]]
        if a and b:
            t = rng.choice(a+b)
            tasks.append(dict(task=f"{k}2-{100+len(tasks):03d}", faults=[i,j],
                              kinds=[data["edits"][n][2] for n in (i, j)],
                              index=t, x=data["stimuli"][t], y=expected[t]))
            if len(tasks) == 16:
                break
    return tasks


def main(root, proposal, jobs):
    check(root, "design")
    check(root, "selection")
    check(root, "judgment")
    t0 = perf_counter()
    out = root/"extra"
    out.mkdir()
    shutil.copyfile(proposal, out/"protocol.md")
    shutil.copytree(root/"source", out/"source")
    for folder in ("calibration", "screen"):
        (out/folder).mkdir()
    store(out/"parent.json", dict(judgment=digest(root/"judgment.json")))
    for k in MAPS:
        path = Path("calibration")/(k+".json.gz")
        data = read(root/path)
        data["tasks"] = new_cases(k, data)
        store(out/path, data)
        print(k, len(data["tasks"]), flush=True)

    def worker(args):
        res = screen(*args)
        store(out/"screen"/(res["task"]+".json.gz"), res)
        return len(res["keep"])

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        sizes = list(pool.map(worker, schedule(out, "screen")))
    checkpoint(out, "design", ["source", "protocol.md", "parent.json", "calibration", "screen"],
               perf_counter()-t0, jobs)
    print(f"{len(sizes)} tasks, {sum(sizes)} survivors, largest set {max(sizes)}", flush=True)


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("proposal", type=Path)
    cli.add_argument("--jobs", type=int, default=8)
    arg = cli.parse_args()
    main(arg.out, arg.proposal, arg.jobs)
