"""Verify paired artifacts, optionally regenerating HDL samples and SAT verdicts from source."""
import argparse
import hashlib
import json
from pathlib import Path
import gzip
import re
from tempfile import TemporaryDirectory

from build import build, testbench
from prove import prove, miter
from run import generate
from score import report
from stimuli import PHASES
from witness import execute


def trace(file):
    data=file.read_bytes()
    if file.suffix==".gz":
        data=gzip.decompress(data)
    # Verilator appends host speed and memory statistics after the actual waveform.
    data=re.sub(rb"(?m)^(- Verilator: .*?); walltime .*$", rb"\1", data)
    return re.sub(rb"(?m)^- Verilator: cpu .*$", b"", data)


def check(inputs, summaries, rerun):
    paired={}
    for version in ("R13","R14"):
        record=inputs/version
        metadata=json.loads((record/"build.json").read_text())
        assert not metadata["exit"] and testbench()==(record/"Test.sv").read_text()
        for file,h in metadata["files"].items():
            assert hashlib.sha256((record/"rtl"/file).read_bytes()).hexdigest()==h
        assert miter((record/"rtl/ArrayMultiplier.sv").read_text())==(record/"formal/miter.sv").read_text()
        proof=json.loads((record/"formal/verdict.json").read_text())
        assert proof["source"]==metadata["files"]["ArrayMultiplier.sv"]
        for label,value in proof["proved"].items():
            log=(record/"formal"/(label+".log")).read_text()
            assert value==("no model found: SUCCESS!" in log)
            assert value!=("model found: FAIL!" in log)
        stats,rows=report(record)
        assert stats==json.loads((summaries/version/"summary.json").read_text())
        assert rows==(summaries/version/"directed.tsv").read_text()
        paired[version]=stats
        if rerun:
            with TemporaryDirectory() as temp:
                work=Path(temp)
                out=work/version
                build(record/"rtl",out,work/"obj")
                exe=work/"obj/VTest"
                execute(out,exe)
                (out/"validation").mkdir()
                for phase in PHASES:
                    generate(out/"validation",exe,phase)
                for p in ("public/trace.tsv","public/stdout.log","public/inputs.txt"):
                    assert trace(out/p)==trace(record/p),p
                for artifact in (out/"validation").iterdir():
                    assert trace(artifact)==trace(record/"validation"/artifact.name), artifact.name
                prove(out)
                assert proof==json.loads((out/"formal/verdict.json").read_text())
                assert report(out)==(stats,rows)
        print(version,"checks passed",stats["aggregate_without_directed"]["written"],"transactions")
    for phase in PHASES:
        assert len({v["phases"][phase]["input_sha256"] for v in paired.values()})==1
    print("Identical driven waveforms across versions.")


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("inputs",type=Path)
    cli.add_argument("summaries",type=Path)
    cli.add_argument("--rtl",action="store_true")
    opt=cli.parse_args()
    check(opt.inputs,opt.summaries,opt.rtl)
