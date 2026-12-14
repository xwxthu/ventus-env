"""Insert a one-shot fault in the *generated* TensorCore result queue.

The Verilator tree is read only. Require an exact match to the enqueue block
in each of the two SM instances, otherwise fail rather than guess a new ABI.
"""
import difflib
from pathlib import Path
import sys

QUEUE = 'vlSelfRef.__PVT__pipe__DOT__tensorcore__DOT__result_v__DOT__ram'
MARK = QUEUE + '[32U] = 0xffffffffU;'
BLOCK = 'if (__PVT__pipe__DOT__tensorcore__DOT__result_v__DOT__unnamedblk1__DOT__do_enq) {'


def instrument(build, out):
    files = []
    for src in sorted(build.glob("Vdut_SM_wrapper*__[0-9]*.cpp")):
        if "__Slow" in src.name:
            continue
        old = src.read_text()
        if MARK not in old:
            continue
        if old.count(MARK) != 1 or old.count(BLOCK) != 1:
            raise ValueError(src)
        body = old.split(BLOCK)[1].split(MARK)[0]
        if any(body.count(f"{QUEUE}[{i}U]") != 1 for i in range(32)):
            raise ValueError("ambiguous result vector")
        if "TCArray_0__DOT__fifo__DOT__ram[0U]" not in body:
            raise ValueError("unexpected tensor mapping")
        new = 'extern "C" void matrix_result(unsigned int*);\n' + old.replace(
            MARK, MARK + f"\n        matrix_result(&{QUEUE}[0U]);")
        (out/src.name).write_text(new)
        (out/(src.name+".patch")).write_text("".join(difflib.unified_diff(
            old.splitlines(True), new.splitlines(True), 'a/'+src.name, 'b/'+src.name)))
        files.append(src.name)
    if len(files) != 2:
        raise ValueError(f"expected one enqueue per SM, got {files}")
    (out/"files.txt").write_text("".join(f+"\n" for f in files))


if __name__ == "__main__":
    instrument(Path(sys.argv[1]), Path(sys.argv[2]))
