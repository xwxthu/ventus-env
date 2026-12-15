"""Finite edits, HDL simulation, and disagreement miters for the four frozen designs."""
from hashlib import sha256
from pathlib import Path
import gzip
import json
import os
import re
import subprocess
import tempfile

from contracts import MAPS

HERE = Path(__file__).resolve().parent


def fingerprint(s):
    return sha256(s.encode()).hexdigest()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def store(path, obj):
    blob = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
    with path.open("xb") as f:
        f.write(gzip.compress(blob, compresslevel=3, mtime=0) if path.suffix == ".gz" else blob)


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


# Internal FCMP buses and full input buses eligible for bit-position replacements.
WIDTH = {"io_in": 32, "io_a": 32, "io_b": 32, "_a_minus_b_T_2": 33}
# Frozen same-width internal alternatives are terminal expressions only (no cycles).
WIRES = {
    "C": [["io_isInf_0", "io_isNaN_0", "isSubnormalOrZero"]],
    "R": [["io_signIn", "io_stickyIn", "io_roundIn"]],
    "F": [["io_a", "io_b"], ["decode_a_isNaN", "decode_b_isNaN", "hasNaN", "bothZero",
                             "same_sign", "uint_less"]],
    "A": [["io_in_0_valid", "io_in_1_valid", "io_out_ready"], ["io_in_0_bits", "io_in_1_bits"]]
}
# A positioned token is an operator, sized literal, complete select range, or signal.
LEX = re.compile(r"(?P<op>==|!=|[&|^~+\-])|(?P<const>\d+'h[0-9a-fA-F]+)"
                 r"|(?P<index>\[\d+(?::\d+)?\])|(?P<id>\b[a-zA-Z_]\w*)")


def edits(k, source):
    """Enumerate deterministic reversible edits, preserving line/column labels from the RTL."""
    body = False
    target = ""
    previous = ""
    for line_no, line in enumerate(source.splitlines(), 1):
        code = line.split("//")[0]
        if code.strip() == ");":
            body = True
        if not body:
            continue
        start = re.match(r"^\s*(?:wire(?:\s*\[\d+:\d+\])?|assign)\s+(\w+)\s*=(?!=)", code)
        if start:
            target = start[1]
            offset = start.end()
            previous = "="
        elif target:
            offset = 0
        else:
            continue
        for mt in LEX.finditer(code, offset):
            token = mt[0]
            kind = mt.lastgroup
            replacements = ()
            if kind == "op":
                unary = (code[:mt.start()].strip() or previous).rstrip().endswith(("(", "=", "~", "?", ":", "&", "|", "^", "{"))
                if token in "&|^":
                    replacements = "&|^"
                elif token in ("==", "!="):
                    replacements = ["==", "!="]
                elif token == "~" or (unary and token == "+"):
                    replacements = ["~", "+"]
                elif token in "+-":
                    replacements = ["+", "-"]
            elif kind == "const":
                n = int(token.split("'")[0])
                numbers = range(1 << n) if n <= 4 else sorted({0, 1, 2, (1 << n) - 1, 1 << (n - 1)})
                replacements = [f"{n}'h{v:x}" for v in numbers]
            elif kind == "index":
                name = re.search(r"(\w+)$", code[:mt.start()])[1]
                w = 23 if k == "R" and name == "io_in" else WIDTH[name]
                bounds = list(map(int, token[1:-1].split(":")))
                span = bounds[0] - bounds[-1]
                replacements = [f"[{i+span}:{i}]" if span else f"[{i}]" for i in range(w - span)]
            else:
                for group in WIRES[k]:
                    if token in group and (token.startswith("io_") and k != "C" or
                                            target in {"io_isSNaN", "io_isPosInf", "io_isInf", "io_isNaN",
                                                       "io_isSubnormal", "io_isZero", "io_isSubnormalOrZero",
                                                       "io_eq", "io_le", "io_lt", "io_fflags"}):
                        replacements = group
            for new in replacements:
                if new != token:
                    yield [line_no, mt.start(), kind, token, new]
            # Include intervening punctuation when identifying a unary plus replacing inversion.
            previous = code[:mt.end()]
        if ";" in code:
            target = ""


def patch(source, edit):
    line, col, kind, old, new = edit
    lines = source.splitlines(keepends=True)
    original = lines[line - 1]
    assert original[col:col + len(old)] == old
    lines[line - 1] = original[:col] + new + original[col + len(old):]
    return "".join(lines)


def instances(key, sources):
    """One set of named ports and a flat, normalized result for each instance."""
    m = MAPS[key]
    modules, wiring = [], []
    for i, source in enumerate(sources):
        original = source[source.index("module " + m.module + "("):]
        modules.append(re.sub(r"//[^\n]*", "", original).replace("module " + m.module + "(", f"module D{i}("))
        conns, outputs = [], []
        pos = m.width
        for name, width in m.inputs:
            pos -= width
            conns.append(f".io_{name}(x[{pos+width-1}:{pos}])")
        assert pos == 0
        for name, width in m.additional + m.primary:
            var = f"v{i}_{name}"
            wiring.append(f"wire [{width-1}:0] {var};")
            conns.append(f".io_{name}({var})")
            if name == "out_bits":
                var = f"(v{i}_out_valid ? {var} : 32'h0)"
            outputs.append(var)
        wiring.append(f"D{i} u{i}({','.join(conns)});")
        wiring.append(f"wire [{m.total-1}:0] z{i} = " + "{" + ",".join(outputs) + "};")
    return "\n".join(modules), "\n".join(wiring)


def cmd(cwd, args):
    result = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=240,
                            env={**os.environ, "LC_ALL": "C"})
    if result.returncode:
        raise RuntimeError((args, result.returncode, result.stderr[-1500:], result.stdout[-500:]))
    if result.stderr.strip():
        raise RuntimeError((args, result.stderr[:1000]))
    return result.stdout


def simulate(key, sources, inputs):
    """Return raw Icarus output bits, not just a pass/fail label."""
    assert sources and inputs
    m = MAPS[key]
    decls, body = instances(key, sources)
    fmt = " ".join("%h" for _ in sources)
    names = ", ".join(f"z{i}" for i in range(len(sources)))
    tb = f"""{decls}
module TB;
reg [{m.width-1}:0] x;
{body}
integer f;
initial begin
 f = $fopen("input.dat", "r");
 while ($fscanf(f, "%h", x) == 1) begin
   #1;
   $display("{fmt}", {names});
 end
 $finish(0);
end
endmodule
"""
    with tempfile.TemporaryDirectory() as name:
        p = Path(name)
        (p / "tb.sv").write_text(tb)
        (p / "input.dat").write_text("".join(f"{v:x}\n" for v in inputs))
        cmd(p, ["iverilog", "-g2012", "-s", "TB", "-o", "v", "tb.sv"])
        data = cmd(p, ["vvp", "v"])
    rows = [[int(v, 16) for v in r.split()] for r in data.splitlines()]
    assert len(rows) == len(inputs) and all(len(r) == len(sources) for r in rows)
    return rows


def solve(key, sources, ports):
    """Either a candidate disagreement or UNSAT. Inputs are legal under the frozen contract."""
    assert len(sources) >= 2
    m = MAPS[key]
    decls, body = instances(key, sources)
    width = m.total if ports == "all" else m.primary_width
    differences = " || ".join(f"(z0[{width-1}:0] != z{i}[{width-1}:0])" for i in range(1, len(sources)))
    top = f"""{decls}
module Miter(input [{m.width-1}:0] x, output conflict);
{body}
assign conflict = {m.legal} && ({differences});
endmodule
"""
    with tempfile.TemporaryDirectory() as name:
        p = Path(name)
        (p / "miter.sv").write_text(top)
        text = cmd(p, ["yosys", "-p", "read_verilog -sv miter.sv; hierarchy -top Miter; proc; "
                       "flatten; opt; check -assert; sat -set conflict 1 -show x"])
    raw = text[text.index("SAT solving finished"):text.index("End of script.")]
    if "no model found." in raw:
        return None, raw
    assert "model found:" in raw
    bits = re.search(r"^\s*\\x\s+\S+\s+\S+\s+([01]+)\s*$", raw, re.M)[1]
    assert len(bits) == m.width
    return int(bits, 2), raw
