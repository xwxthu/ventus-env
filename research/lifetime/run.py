#!/usr/bin/env python3
"""Run one of the four isolated RTL interventions with the upstream case list."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import sys

here = Path(__file__).resolve().parent
ventus = here.parents[1]
sys.path.insert(0, str(ventus / "research/scripts"))
import regression


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def launch():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache", choices=("nocache", "withcache"))
    p.add_argument("observer", choices=("rtl", "gvm"))
    p.add_argument("--jobs", type=int, default=32)
    p.add_argument("--build", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    cache = "no-cache" if args.cache == "nocache" else "with-cache"
    observer = args.observer
    mode = f"{args.cache}-{observer}"
    out = args.out.resolve() / mode
    build = args.build.resolve()
    if (build / "exit-code").read_text().strip() != "0":
        raise ValueError("Build is not marked successful")
    patch = build / "1.patch"
    f = build / "overlay/lib" / f"libVentus{observer.upper()}-{args.cache}.so"
    ref = args.reference.resolve()
    install = Path(os.environ["VENTUS_INSTALL_PREFIX"])
    checks = [f, ref / "lib/libgvmref.so", install / f"lib/lib{observer}_driver.so",
              Path(__file__), Path(regression.__file__), build / "source.rev", build / "spike.rev",
              build / "gpgpu/ventus/src/pipeline/scoreboard.scala", build / "gpgpu/ventus/src/L2cache/Scheduler.scala",
              build / "modules.txt", build / "libraries.sha256", *([patch] if patch.exists() else [])]
    if observer == "rtl":
        checks[2] = install / "lib/librtlsim_driver.so"
    config = dict(variant=mode, command=sys.argv, build=str(build),
                  hashes={str(file): digest(file) for file in checks})
    out.mkdir(parents=True)
    (out / "inputs.json").write_text(json.dumps(config, indent=2) + "\n")
    regression.MATRIX = f"{observer}-{cache}:rtl-{cache}"
    os.environ["LD_LIBRARY_PATH"] = f"{f.parent}:" + os.environ["LD_LIBRARY_PATH"]
    os.environ.update(VENTUS_GVM_STORE="1", VENTUS_GVM_DRAIN="1", VENTUS_GVM_DISASM_CACHE="1")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    settings = argparse.Namespace(repeat=1, jobs=args.jobs, seed=10086, numa="auto",
                                  coverage=True, dry_run=False, timeout_scale=4.0, overlay=None, reference=ref)
    return regression.launch(out, settings)


if __name__ == "__main__":
    sys.exit(launch())
