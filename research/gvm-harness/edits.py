"""Enumerate prospective ScalarALU edits and screen them in independent Icarus instances.

This module never reads the original design, held-out vectors or mutation labels.
The only oracle is the public RV32I specification of the ten visible functions.
"""
from collections import Counter
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import time

from alu import VISIBLE, reference
from deepseek import save
from harness import sha
from trial import TOK, patch

GROUPS = (("+", "-"), ("&", "|", "^"), ("==", "!="), (">", "<", ">=", "<="), ("io_in1", "io_in2"))
BATCH = 96


def generate(src):
    """Bidirectional operator, operand, function-code and bit/range substitutions."""
    # Wire declarations are immutable. Avoid out-of-range bit numbers and reversed ranges.
    widths = {name: int(msb) + 1 for msb, name in
              re.findall(r"\b(?:input|wire)\s+\[(\d+):0\]\s+(\w+)", src)}
    widths["io_in1"] = widths["io_in2"]
    for number, line in enumerate(src.splitlines(), 1):
        if not 96 <= number <= 200:
            continue
        start = line.index("=") + 1 if line.lstrip().startswith(("wire ", "assign ")) else 0
        occurrence = Counter()
        for match in TOK.finditer(line):
            token = match.group()
            occurrence[token] += 1
            if match.start() < start:
                continue
            alternatives = next((group for group in GROUPS if token in group), ())
            if token.startswith("5'h"):
                alternatives = tuple(f"5'h{i:X}" for i in range(32))
            if token.isdigit():
                prefix, suffix = line[:match.start()], line[match.end():]
                left = re.search(r"(\w+)\[(?:(\d+):)?$", prefix)
                right = re.match(r"(?::(\d+))?\]", suffix)
                if left and right and left[1] in widths:
                    lo = int(right[1] or 0)
                    hi = int(left[2]) + 1 if left[2] else widths[left[1]]
                    alternatives = tuple(map(str, range(lo, hi)))
            for value in alternatives:
                if value != token:
                    yield dict(line=number, old=token, occurrence=occurrence[token], new=value)


def extra():
    """Probes for screening. No overlap with the judge's fixed edge grid by construction."""
    rng = random.Random(715537)
    pairs = [(1 << i, (i + 3) * 0x9E3779B1 & 0xffffffff) for i in range(32)]
    pairs.extend((rng.getrandbits(32), rng.getrandbits(32)) for _ in range(32))
    return [(f, x, y) for x, y in pairs for f, _, _ in VISIBLE]


def check_batch(src, edits, vectors, tmp):
    """Each candidate is an ordinary SV module. Report first mismatch, -1 for pass."""
    test = ["module test;", "reg [4:0] f; reg [31:0] x,y,z; integer i,file;"]
    with (tmp/"variants.sv").open("w") as fp:
        for idx, edit in enumerate(edits):
            code = patch(src, edit) if edit else src
            fp.write(code.replace("module ScalarALU(", f"module D{idx}("))
            test.append(f"wire [31:0] v{idx}; D{idx} u{idx}(f,y,x,v{idx},); integer first{idx}=-1;")
        test.append('initial begin i=0; file=$fopen("input.hex","r");')
        test.append('while($fscanf(file,"%x %x %x %x",f,x,y,z)==4) begin #1;')
        for idx in range(len(edits)):
            test.append(f"if(first{idx}<0 && v{idx}!==z) first{idx}=i;")
        test.append("i=i+1; end")
        test.append('$display("%d",i);')
        for idx in range(len(edits)):
            test.append(f'$display("%d",first{idx});')
        test.append("$finish; end endmodule")
        fp.write("\n".join(test))
    (tmp/"input.hex").write_text("".join(f"{f:x} {x:x} {y:x} {reference(f,x,y):x}\n" for f,x,y in vectors))
    subprocess.run(["iverilog", "-g2012", "-s", "test", "-o", "sim", "variants.sv"],
                   check=True, cwd=tmp, timeout=90)
    lines = subprocess.check_output(["vvp", "sim"], cwd=tmp, text=True, timeout=90).splitlines()
    counts = [int(s) for s in lines if re.fullmatch(r" *-?\d+", s)]
    if len(counts) != len(edits)+1 or counts[0] != len(vectors):
        raise ValueError("Incomplete screening")
    return counts[1:]


def screen(src, out):
    """Screen every edit via visible writes, then probe survivors on disjoint inputs."""
    t = time.monotonic()
    edits = list(generate(src))
    with tempfile.TemporaryDirectory() as d:
        def run(options, vectors):
            return [v for i in range(0, len(options), BATCH)
                    for v in check_batch(src, options[i:i+BATCH], vectors, Path(d))]
        first, *visible = run([None, *edits], VISIBLE)
        keep = [i for i, bad in enumerate(visible) if bad < 0]
        probes = run([edits[i] for i in keep], extra())
    result = dict(source=sha(src.encode()), first=first, edits=edits, visible=visible,
                  probe=dict(zip(map(str, keep), probes)), elapsed_s=time.monotonic()-t)
    save(out, result)
    print(out, len(edits), first, len(keep), probes.count(-1), result["elapsed_s"], flush=True)
    return result


def rank(edits, suggestion):
    """Lexicographic fallback. Even an invalid token may give a valid line."""
    def priority(i):
        proposal = edits[i]
        if all(suggestion.get(k) == v for k, v in proposal.items()):
            return 0
        return 1 if suggestion.get("line") == proposal["line"] else 2
    return sorted(range(len(edits)), key=priority)


def select(result, suggestion, budget, probe):
    """Stop at the first survivor within budget. Never use a judge result for selection."""
    for count, i in enumerate(rank(result["edits"], suggestion)[:budget], 1):
        if result["visible"][i] < 0 and (not probe or result["probe"][str(i)] < 0):
            return i, count
    return None, min(len(result["edits"]), budget)
