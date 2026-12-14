"""Post hoc audit of both output ports for the residual inequivalent edits."""
import argparse
from pathlib import Path
import re

from active import variants, write
from alu import run
from campaign import read
from deepseek import save
from harness import sha

PORTS = r"""
module Ports(input [4:0] f,input [31:0] x,y,output data_diff,flag_diff);
wire [31:0] a,b;
wire ca, cb;
D0 original(.io_func(f),.io_in1(x),.io_in2(y),.io_out(a),.io_cmp_out(ca));
D1 proposed(.io_func(f),.io_in1(x),.io_in2(y),.io_out(b),.io_cmp_out(cb));
assign data_diff = a != b;
assign flag_diff = ca != cb;
endmodule
"""
SCRIPT = """read_verilog -sv ports.sv
prep -top Ports -flatten
opt
""" + "".join(f"sat -set f {f} -set {p}_diff 1 -show-inputs\n" for p in ("data", "flag") for f in range(32))


def audit(active, check, out, verify):
    if not verify:
        out.mkdir()
    frozen = read(check / "plan.json")
    assert frozen["freeze"] == sha((active / "freeze.json").read_bytes())
    clean = (check / "ref/dut.sv").read_text()
    assert frozen["gold"] == sha(clean.encode())
    files = dict(read(active / "freeze.json")["files"])
    summary = read(check / "summary.json")
    results = {}
    for case, scores in summary["items"].items():
        path = active / case / "decisions.json"
        assert files[case] == sha(path.read_bytes())
        record = read(path)
        for k in record["18"]["split"]["live"]:
            if k in scores["equivalent"]:
                continue
            key = record["sources"][k]
            code = (check / key / "dut.sv").read_text()
            assert sha(code.encode()) == key
            d = out / f"{case}-{k}"
            if not verify:
                d.mkdir()
            write(d, "ports.sv", variants([clean, code]) + PORTS, verify)
            write(d, "ports.ys", SCRIPT, verify)
            if not verify:
                run(d, ["yosys", "-s", "ports.ys"], "ports.log")
            log = (d / "ports.log").read_text()
            answers = re.findall(r"SAT solving finished - (no model found\.|model found:)", log)
            assert len(answers) == 64
            data, flags = [[f for f, answer in enumerate(answers[i:i+32]) if answer == "model found:"]
                           for i in (0, 32)]
            assert data or flags
            results[d.name] = dict(hash=key, edit=record["indices"][k], data=data, flags=flags)
    if not verify:
        save(out / "summary.json", results)
    assert read(out / "summary.json") == results
    print(results)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("active", "check", "out"):
        p.add_argument(name, type=lambda arg: Path(arg).resolve())
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    audit(a.active, a.check, a.out, a.verify)
