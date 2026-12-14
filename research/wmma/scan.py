#!/usr/bin/env python3
"""Assemble the 64 LLVM MMA variants and compare bits against the pinned DUT and Spike tables."""
import argparse
import itertools
import json
from pathlib import Path
import re
import subprocess

from experiment import LAYOUTS, TYPES, LEGACY

p = argparse.ArgumentParser(description=__doc__)
for flag in ("env", "prefix", "out"):
    p.add_argument("--" + flag, type=lambda x: Path(x).resolve(), required=True)
args = p.parse_args()
out = args.out
out.mkdir(parents=True)
pipe = args.env / "gpgpu/ventus/src/pipeline"
pat = dict(re.findall(r'def\s+(\w+)\s*=\s*BitPat\("b([01?]+)"\)', (pipe / "Instructions.scala").read_text()))
decode = (pipe / "DecodeUnit.scala").read_text()
tables = {}
for table, text in re.findall(r"object IDecodeLUT_(\w+)\s*\{(.*?)(?=^\})", decode, re.M | re.S):
    rows = re.findall(r"^\s*(\w+)\s*->\s*List\(([^()]+?)\)", text, re.M)
    tables[table] = {name: fields.split(",")[23].strip() for name, fields in rows}
assert {k: len(tables[k]) for k in ("IMF", "V", "VL", "VC")} == {"IMF": 75, "V": 154, "VL": 22, "VC": 15}
assert [name for table in tables.values() for name, val in table.items() if val == "Y"] == ["VFTTA_VV"]
assert "c.tc := s(23)" in decode
encoding = (args.env / "spike/riscv/encoding.h").read_text()
defs = {k: int(v, 16) for k, v in re.findall(r"#define ((?:MATCH|MASK)_\w+) (0x[\da-fA-F]+)", encoding)}
names = [k[6:] for k in defs if k.startswith("MATCH_") and "MASK_" + k[6:] in defs]
care = {}
for backend in ("sim-verilator", "sim-verilator-nocache"):
    text = (args.env / f"gpgpu/{backend}/gvm_care_insns.cpp").read_text()
    block = text.split("#define VREG_INSNS ", 1)[1].split("#define", 1)[0]
    care[backend] = [(int(m, 16), int(v, 16)) for m, v in re.findall(r"\{(0x[\da-f]+),\s*(0x[\da-f]+),", block)]
instructions = []
for (m, n), (a, b), (ab, cd) in itertools.product(itertools.product((8, 16), repeat=2), LAYOUTS, TYPES):
    k = 8 if ab == "tf32" else 16
    code = f"mma.m{m}n{n}k{k}.{a}.{b}.{cd}.{ab}.{ab}.{cd}"
    shape = int(m == 16) | (int(n == 16) << 1) | (int(k == 8) << 2)
    typ = {"tf32": 0, "f16": 1, "bf16": 2}[ab]
    word = (typ << 28 | shape << 25 | 6 << 20 | 4 << 15 | int(a == "col") << 14 |
            int(b == "row") << 13 | int(cd == "f32") << 12 | 8 << 7 | 0x0a)
    instructions.append((code, word, f"{code} v8,v4,v6"))
instructions.append((LEGACY.name, LEGACY.opcode, "vftta.vv v8,v6,v4"))
(out / "isa.S").write_text(".text\n" + "".join(i[2] + "\n" for i in instructions))
tools = args.prefix / "bin"
commands = [[tools / "clang", "-target", "riscv32", "-mcpu=ventus-gpgpu", "-c", "isa.S", "-o", "isa.o"],
            [tools / "llvm-objdump", "-d", "--mattr=+v,+zfinx", "isa.o"]]
(out / "commands.json").write_text(json.dumps(commands, default=str))
for cmd, log in zip(commands, ("compile.log", "isa.dump")):
    with (out / log).open("wb") as f:
        subprocess.run(cmd, check=True, cwd=out, stdout=f, stderr=f)
words = [int.from_bytes(bytes.fromhex(b), "little") for b in
         re.findall(r"^\s*[0-9a-f]+:\s*((?:[a-f0-9]{2}\s+){4})", (out / "isa.dump").read_text(), re.M)]
assert len(words) == len(instructions) == len(set(words)) == 65
record = []
for word, (code, expected, _) in zip(words, instructions):
    assert word == expected, code
    # The pinned decoder routes 0x0b to VC and 0x0a to default IMF.
    table = "VC" if word & 127 == 0x0b else "IMF"
    matches = [key for key in tables[table] if re.fullmatch(pat[key].replace("?", "."), f"{word:032b}")]
    spike = [name for name in names if word & defs["MASK_" + name] == defs["MATCH_" + name]]
    match_care = [sim for sim, fields in care.items() if any((word & mask) == val for mask, val in fields)]
    if table == "IMF":
        assert not matches and not match_care and sum(s.startswith("MMA_") for s in spike) == 1
    else:
        assert matches == ["VFTTA_VV"] and len(match_care) == 2
    record.append({"instruction": code, "word": f"0x{word:08x}", "rtl": matches,
                   "spike_patterns": spike, "vreg_insns": match_care})
(out / "scan.json").write_text(json.dumps(record, indent=2) + "\n")
print("LLVM encodings checked: 64 MMA plus VFTTA")
print("RTL TensorCore / VREG_INSNS: only VFTTA")
