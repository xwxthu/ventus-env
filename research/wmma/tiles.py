#!/usr/bin/env python3
"""Use the existing FP32 VFTTA path as a differential test for packed 8x8 MMA inputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from collections import Counter
import json
import os
import re
import struct
import sys

from experiment import command, sha, save, MODELS

ROOT = Path(__file__).resolve().parent
GUARD = 0x41234567


def as_fp32(data, fmt, idx):
    """Read one packed operand by bit positions, independently of oracle.py's packer."""
    w = data[idx//2 if fmt in ("bf16", "f16") else idx]
    if fmt in ("bf16", "f16"):
        h = (w >> (16*(idx % 2))) & 0xffff
        if fmt == "bf16":
            return h << 16
        return int.from_bytes(struct.pack("<f", struct.unpack("<e", h.to_bytes(2,"little"))[0]), "little")
    if fmt == "tf32":
        return w & 0xffffe000
    if fmt == "f32":
        return w
    raise ValueError(fmt)


def pieces(name, packed):
    isa, shape, la, lb, cd, ab, bb, cc = name.split(".")
    if (isa != "mma" or ab != bb or cd != cc or la not in ("row","col") or lb not in ("row","col")
            or shape not in ("m8n8k8","m8n8k16")):
        raise ValueError(name)
    k = 8 if shape.endswith("k8") else 16
    a,b,c = packed[:64], packed[64:128], packed[128:]
    for r in (0,4):
        for s in (0,4):
            vec = []
            for offset in range(k//8):
                for i in range(r,r+4):
                    for t in range(8*offset,8*offset+8):
                        vec.append(as_fp32(a,ab,i*k+t if la=="row" else t*8+i))
            vec += [GUARD]*(64-len(vec))
            for offset in range(k//8):
                for j in range(s,s+4):
                    for t in range(8*offset,8*offset+8):
                        vec.append(as_fp32(b,ab,j*k+t if lb=="row" else t*8+j))
            vec += [GUARD]*(128-len(vec))
            dest = [i*8+j for i in range(r,r+4) for j in range(s,s+4)]
            vec += [as_fp32(c,cd,index) for index in dest] + [GUARD]*48
            yield k//8, cd, dest, struct.pack("<192I",*vec)


def encode(words, cd):
    raw = struct.pack("<64I",*words)
    if cd == "f16":
        raw = struct.pack("<64e",*struct.unpack("<64f",raw))+struct.pack("<32I", *[GUARD]*32)
    return raw


def prepare(prefix, out, env):
    command(out, env, ["c++","-O2","-std=c++17","-I",prefix/"include",ROOT/"loader.cc",
                       "-L",prefix/"lib","-lventus_driver","-o","loader"], "loader.log")
    elf = {}
    for n in (1,2):
        folder = out/str(n)
        folder.mkdir()
        command(folder, env, [prefix/"bin/clang", "-target","riscv32","-mcpu=ventus-gpgpu",
                              f"-DBLOCKS={n}",ROOT/"start.S",ROOT/"tiles.S","-nostdlib",
                              "-Wl,-T,"+str(prefix/"lib/ldscripts/ventus/elf32lriscv.ld"),
                              "-o","kernel.riscv"],"build.log")
        command(folder,env,[prefix/"bin/llvm-objdump","-d","--mattr=+v,+zfinx","kernel.riscv"],"asm.txt")
        dump = (folder/"asm.txt").read_text()
        entry = re.search(r"^([0-9a-f]+) <probe>:",dump,re.M)[1]
        if len(re.findall(r"\bvftta.vv\b",dump)) != n:
            raise ValueError("Unexpected VFTTA instruction count")
        elf[n] = folder/"kernel.riscv",entry
    return elf


def run_one(root, backend, env, elf, out):
    name, stim = root.parent.parent.name, root.parent.name
    case = out/name/stim/backend
    case.mkdir(parents=True)
    data = (root/"input.bin").read_bytes()
    ref = (root/"result.bin").read_bytes()
    oracle = (root/"expected.bin").read_bytes()
    if ref != data+oracle:
        raise RuntimeError(f"Unverified reference for {root}")
    result = [None]*64
    rows = []
    for index,(n,cd,dest,payload) in enumerate(pieces(name,struct.unpack("<192I",data))):
        wd = case/str(index)
        wd.mkdir()
        program,entry = elf[n]
        (wd/"kernel.riscv").symlink_to(os.path.relpath(program,wd))
        (wd/"input.bin").write_bytes(payload)
        local = dict(env,VENTUS_BACKEND=backend,VENTUS_GVM_COVERAGE=str(wd/"coverage.jsonl"))
        rc = command(wd,local,[out/"loader",entry],"sim.log",check=False,timeout=30)
        log = (wd/"sim.log").read_text(errors="replace")
        errors = len(re.findall(r"GVM (?:ERROR|INTERNAL error|WARN)",log))
        observed = len(re.findall(r"GVM retire: .*VFTTA_VV",log))
        blob = (wd/"result.bin").read_bytes() if (wd/"result.bin").exists() else b""
        ok = rc == 0 and len(blob) == 1024 and blob[:768] == payload and blob[896:] == payload[-128:]
        if backend.startswith("gvm"):
            ok &= errors == 0 and observed == n
        if len(blob) == 1024:
            for dst,word in zip(dest,struct.unpack("<16I",blob[768:832])):
                if result[dst] is not None:
                    raise ValueError("Overlapping output tiles")
                result[dst] = word
        rows.append(dict(rc=rc,issues=errors,retired=observed,blocks=n,ok=ok))
    actual = encode(result,cd) if None not in result else b""
    (case/"packed.bin").write_bytes(actual)
    mismatches = [i for i,(x,y) in enumerate(zip(actual,oracle)) if x!=y]
    report = dict(name=name,stimulus=stim,backend=backend,tiles=rows,
                  ok=all(r["ok"] for r in rows) and actual == oracle,
                  mismatched_byte_indices=mismatches,input_sha256=sha(root/"input.bin"),
                  expected_sha256=sha(root/"expected.bin"))
    save(case/"report.json",report)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("full",type=Path,help="Full archived experiment from reproduce.sh")
    p.add_argument("prefix",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--jobs",type=int,default=2)
    p.add_argument("--backends",nargs="+",choices=MODELS,default=MODELS)
    p.add_argument("--limit",type=int)
    a=p.parse_args()
    out, prefix = a.out.resolve(), a.prefix.resolve()
    out.mkdir()
    env={k:v for k,v in os.environ.items() if not k.startswith(("GVM_","VENTUS_"))}
    env.update(VENTUS_INSTALL_PREFIX=str(prefix), LD_LIBRARY_PATH=str(prefix/"lib"),
               VENTUS_VERILATOR_SEED="10086",VENTUS_SPIKE_LOG="0")
    elf=prepare(prefix,out,env)
    roots=sorted(a.full.resolve().glob("mma.m8n8k*/*/fixed"))
    if len(roots)!=32:
        raise ValueError("Expected two stimuli for each of sixteen MMA forms")
    save(out/"manifest.json",dict(argv=sys.argv,source=str(a.full.resolve()),prefix=str(prefix),
         digests={str(f):sha(f) for f in [ROOT/"tiles.S",ROOT/"tiles.py",*(x[0] for x in elf.values()),
                                                  *(prefix/"lib").glob("libVentus*-*cache.so")]}))
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        futures=[pool.submit(run_one,r,b,env,elf,out) for r in roots[:a.limit] for b in a.backends]
        reports=[f.result() for f in futures]
    save(out/"reports.json",reports)
    print(Counter((x["backend"],x["ok"]) for x in reports))
    return int(not all(x["ok"] for x in reports))


if __name__ == "__main__":
    sys.exit(main())
