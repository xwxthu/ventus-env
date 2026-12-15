#!/usr/bin/env python3
"""Reapply the R5 patches privately, verify the tracked files and bind the library digest."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from measure import REF, REPO, digest

BASE = "44b121e9f068ef8a2ddb50447d6ad2debdcc9948"
VERSION = "d264ace1797d1f1480e623deef2d3c25dd248ffd"


def git(*args):
    return subprocess.check_output(["git", "-C", REPO / "spike", *args])


def audit():
    build = REF.parent
    assert (build / "exit-code").read_text().strip() == "0"
    assert (build / "source.rev").read_text().strip() == BASE
    subprocess.run(["sha256sum", "--quiet", "--check", "libraries.sha256"], cwd=build, check=True)
    patches = sorted(build.glob("*.patch"))
    assert [p.name for p in patches] == ["1.patch", "2.patch"]
    modified = git("diff", "--name-only", BASE, VERSION).decode().splitlines()
    with tempfile.TemporaryDirectory() as scratch:
        # Reconstruct an isolated tree without touching the working checkout.
        subprocess.run(["tar", "-xf", "-"], input=git("archive", BASE), cwd=scratch, check=True)
        for patch in patches:
            subprocess.run(["git", "apply", "--whitespace=nowarn", patch], cwd=scratch, check=True)
        blobs = git("ls-tree", "-r", VERSION).decode().splitlines()
        for line in blobs:
            header, path = line.split("\t", 1)
            mode, kind, oid = header.split()
            assert kind == "blob"
            for tree in (build / "spike", Path(scratch)):
                p = tree / path
                assert p.is_symlink() == (mode == "120000"), p
                raw = str(p.readlink()).encode() if p.is_symlink() else p.read_bytes()
                assert hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == oid, p
    lib = REF / "lib/libgvmref.so"
    return dict(base=BASE, patches={p.name:digest(p) for p in patches}, equivalent=VERSION,
                changed=modified, matched_tracked_files=len(blobs), library=str(lib), sha256=digest(lib))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    value = json.dumps(audit(), indent=2) + "\n"
    output = args.archive / "spike-check.json"
    if args.verify:
        assert output.read_text() == value
    else:
        with output.open("x") as stream:
            stream.write(value)
    print(value, end="")
