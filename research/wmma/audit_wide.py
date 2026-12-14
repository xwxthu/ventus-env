"""Audit the shape sweep against the actual binaries, traps and stored words."""
import csv
from collections import Counter
import json
import math
import re
import struct
from pathlib import Path
import sys

from experiment import sha
from wide import CASES, generate


def require(test, source):
    if not test:
        raise ValueError(source)


def audit(directory):
    reports = Counter()
    tags = Counter()
    seen = set()
    with (directory/"results.csv").open() as fp:
        for row in csv.DictReader(fp):
            name, case, mode = row["name"], row["case"], row["mode"]
            require((name,case,mode) not in seen, row)
            seen.add((name,case,mode))
            wd = directory/name/case
            d = wd/mode
            _, shape, la, lb, cd, ab, bb, dd = name.split(".")
            m, n, k = map(int, re.fullmatch(r"m(\d+)n(\d+)k(\d+)", shape).groups())
            require(ab==bb and cd==dd and k==(8 if ab=="tf32" else 16), name)
            require((ab,cd) in (("f16","f16"),("f16","f32"),("tf32","f32"),("bf16","f32"))
                    and m in (8,16) and n in (8,16) and la in ("row","col") and lb in ("row","col"), name)
            require(case in CASES and mode in ("stock","fixed") and row["rc"]=="0", d)
            payload, ref = generate(m,n,la,lb,ab,cd,case)
            require((wd/"operands.bin").read_bytes()==payload and (wd/"expected.bin").read_bytes()==ref, wd)
            require(payload in (wd/"kernel.riscv").read_bytes(), wd)
            require(row["elf_sha"] == sha(wd/"kernel.riscv") and row["payload_sha"] == sha(wd/"operands.bin"), wd)
            require((d/"kernel.riscv").resolve() == (wd/"kernel.riscv").resolve(), d)
            inst = int(row["word"],16)
            require((inst >> 25 & 7) == int(m==16)+2*int(n==16)+4*int(k==8), d)
            require((inst >> 28, inst >> 12 & 7) ==
                    ({"tf32":0,"f16":1,"bf16":2}[ab],
                     int(cd=="f32")+2*int(lb=="row")+4*int(la=="col")), d)
            require((inst >> 20 & 31, inst >> 15 & 31, inst >> 7 & 31, inst & 127) == (8,4,12,10), d)
            actual = (d/"result.bin").read_bytes()
            require(len(actual)==1024, d)
            if row["status"] == "match":
                fmt = "e" if cd=="f16" else "f"
                width = struct.calcsize("<"+fmt)
                useful = m*n*width
                require(actual[useful:] == ref[useful:], d)
                nans = 0
                for i in range(0,useful,width):
                    x,y = actual[i:i+width], ref[i:i+width]
                    if math.isnan(struct.unpack("<"+fmt, y)[0]):
                        require(math.isnan(struct.unpack("<"+fmt, x)[0]), d)
                        nans += 1
                    else:
                        require(x==y, d)
                require(int(row["nan"])==nans and row["guard"]==row["wrong"]=="0", d)
                if mode=="fixed":
                    tags["elements"] += m*n
                    tags["nan"] += nans
                    tags["guards"] += (1024-useful)//4
            else:
                tag,cause,epc,_ = struct.unpack("<4I",actual[768:784])
                require(tag==0x74726170 and epc==int(row["pc"],16) and row["status"]==f"trap-{cause}", d)
            reports[(mode,row["status"])] += 1
    require(len(seen)==384 and reports=={("stock","match"):165, ("fixed","match"):192,
                ("stock","trap-2"):18, ("stock","trap-5"):9}, reports)
    print(json.dumps({"rows":len(seen),"fixed":tags,
                      "outcomes":{"/".join(k):n for k,n in sorted(reports.items())}}, indent=2))


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
