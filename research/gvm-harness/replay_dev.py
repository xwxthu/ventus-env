"""Materialize reviewed byte-identical fixes, deduplicate, rebuild and replay all three kernels."""
import argparse
import json
from pathlib import Path
import os
import subprocess
import sys
from campaign import read, response, RESEARCH, TOP
from harness import sha, check
from deepseek import save

def git(repo, *args):
    return subprocess.check_output(["git", "-C", TOP/repo, *args])

def restore(archive, output):
    manifest = read(archive/"manifest.json")
    catalog = read(RESEARCH/"faults/private/cases.json")
    base = catalog["gpgpu_commit"]
    restored = {}
    for name, job in manifest["tasks"].items():
        work = archive/name
        if read(work/"review.json")["decision"] != "needs_validation":
            continue
        patch = check(Path(job["dut"]), read(work/"task.json"), response(work/"model"))
        assert patch.pop("diff") == (work/"candidate.patch").read_text()
        assert patch == read(work/"review.json")
        path = catalog["cases"][job["case"]]["source"]
        clean = git("gpgpu", "show", base+":"+path)
        if patch["path"] != path or sha(clean) != patch["candidate_sha256"]:
            continue
        # Only apply the archived patch after checking its unique, independently regenerated diff.
        target = output/name
        (target/path).parent.mkdir(parents=True)
        (target/path).write_bytes((Path(job["dut"])/path).read_bytes())
        subprocess.run(["git","apply",work/"candidate.patch"], cwd=target, check=True)
        if (target/path).read_bytes() != clean:
            raise ValueError("Nonidentical reconstruction")
        restored[name] = dict(case=job["case"], path=path, digest=sha(clean))
    save(output/"restored.json",restored)
    if {j["case"] for j in restored.values()} != {"F01","F02"}:
        raise ValueError("Unexpected development set")
    # Prove every archival mutant was produced by exactly the documented one-line change.
    for k, case in catalog["cases"].items():
        if k not in ("F01", "F02"):
            continue
        fault = RESEARCH/"faults/private"/case["patch"]
        job = next(t for t in manifest["tasks"].values() if t["case"] == k)
        directory = output/k
        path = case["source"]
        (directory/path).parent.mkdir(parents=True)
        (directory/path).write_bytes(git("gpgpu","show",base+":"+path))
        subprocess.run(["git","apply",fault], cwd=directory, check=True)
        assert (directory/path).read_bytes() == (Path(job["dut"])/path).read_bytes()
    return base

def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    out = args.out.resolve()
    out.mkdir(mode=0o700)
    base = restore(args.archive.resolve(), out)
    # One common target tree for all restored candidates. Build one RTL and one GVM library.
    env = dict(os.environ, GPGPU_REV=base, SPIKE_REV="44b121e9f068ef8a2ddb50447d6ad2debdcc9948",
               TARGETS="both", MODES="nocache")
    subprocess.run(["bash",RESEARCH/"scripts/variant.sh",out/"rebuilt"],env=env,check=True)
    for suite in ("pair","holdout"):
        subprocess.run([sys.executable, RESEARCH/"scripts/probes.py", out/suite,"--suite",suite,
                        "--overlay",out/"rebuilt/overlay","--seed","7919","--jobs","6",
                        "--backend","spike","rtl-no-cache","gvm-no-cache"],check=True)

if __name__ == "__main__":
    main()
