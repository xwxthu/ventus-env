"""Check the archived three-stage experiment and regenerate the thesis table.

No measurements are taken here. The four inputs are the output directories of
reproduce.sh, tiles.py, link-monitor.sh, and monitor.py. The output is new.
"""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import struct

from experiment import MODELS, MODERN, save
from monitor import BACKENDS, MUTANTS, probes, expected
from oracle import vector
from tiles import pieces, encode


def require(test, detail):
    if not test:
        raise ValueError(str(detail))


def read(path):
    return json.loads(path.read_text())


def records(path):
    with path.open(newline="") as fp:
        return list(csv.DictReader(fp))


def native(matrix, tiles):
    require((matrix/"exit-code").read_text().strip() == "0", "incomplete matrix run")
    for name, count in (("stock", 393440), ("fixed", 0)):
        require((matrix/"variants"/name/"decode.log").read_text().splitlines() == [
            "compressed_decode_count=46080", "mma_decode_count=2097152",
            f"misrouted={count}"], name)
    compressed = [(matrix/"variants"/m/"compressed.tsv").read_bytes() for m in ("stock", "fixed")]
    require(compressed[0] == compressed[1] and len(compressed[0].splitlines()) == 46080, "RVC")
    scan = read(matrix/"scan/scan.json")
    require(len(scan) == 65 and all(not s["rtl"] and not s["vreg_insns"] for s in scan[:-1])
            and scan[-1]["rtl"] == ["VFTTA_VV"], "ISA scan")
    rows = records(matrix/"full/results.csv")
    require(len(rows) == 134, "program row count")
    for row in rows:
        wd = matrix/"full"/row["case"]/row["stimulus"]/row["model"]
        report = read(wd/"record.json")
        require({k:"" if v is None else str(v) for k,v in report.items()} == row, wd)
        if row["status"] == "undefined_rtl":
            require(re.search("UNDEFINED INSTRUCTION.*PC 0x80000084: 0x1062340a",
                              (wd/"sim.log").read_text()), wd)
        if row["status"] == "match":
            actual = wd/("direct.bin" if row["model"] == "direct" else "result.bin")
            require(actual.read_bytes()[-256:] == (wd/"expected.bin").read_bytes(), wd)
        if row["status"] in ("trap", "split_instruction"):
            trap, cause, epc, tval = struct.unpack("<4I", (wd/"result.bin").read_bytes()[768:784])
            require(trap == 0x74726170 and cause == int(row["cause"]) and
                    row["first"] == f"tval=0x{tval:08x}" and
                    epc == int(row["pc"],16) + 2*(row["status"] == "split_instruction"), wd)
    require(Counter((r["model"],r["status"]) for r in rows if r["case"].startswith("mma.")) ==
            {("direct","match"):32, ("fixed","match"):32, ("stock","match"):14, ("stock","trap"):18,
             **{(m,"undefined_rtl"):1 for m in MODELS}}, "MMA path")
    traps = Counter(r["cause"] for r in rows if r["case"].startswith("mma.") and r["status"]=="trap")
    require(traps == {"2":12, "5":6}, "MMA exception cause")
    reports = read(tiles/"reports.json")
    require(len(reports) == 128 and all(r["ok"] for r in reports), "tiling summaries")
    unique, launches = set(), 0
    for form in MODERN:
        for stim in ("exact", "boundary"):
            data, ref, _ = vector(form, stim)
            base = matrix/"full"/form.name/stim/"fixed"
            require((base/"input.bin").read_bytes() == struct.pack("<192I",*data), base)
            require((base/"expected.bin").read_bytes() == struct.pack("<64I",*ref), base)
            for backend in MODELS:
                wd = tiles/form.name/stim/backend
                out = [None]*64
                for i,(n,cd,indices,payload) in enumerate(pieces(form.name, data)):
                    d = wd/str(i)
                    launches += 1
                    require((d/"input.bin").read_bytes() == payload, d)
                    unique.add((n,payload))
                    result = (d/"result.bin").read_bytes()
                    require(result[:768]==payload and result[896:]==payload[-128:], d)
                    for j,word in zip(indices, struct.unpack("<16I",result[768:832])):
                        require(out[j] is None, d)
                        out[j] = word
                    if backend in BACKENDS:
                        log = (d/"sim.log").read_text()
                        require(len(re.findall("GVM retire: .*VFTTA_VV", log)) == n
                                and not re.search("GVM (?:ERROR|INTERNAL error|WARN)",log), d)
                require(encode(out,cd) == (wd/"packed.bin").read_bytes() == (base/"expected.bin").read_bytes(), wd)
    return {"program_rows":len(rows), "tile_launches":launches, "unique_tiled_inputs":len(unique)}


def validate_online(tiles, build, online):
    require((build/"exit-code").read_text().strip()=="0", "overlay build incomplete")
    for line in (build/"libraries.sha256").read_text().splitlines():
        digest, name = line.split()
        require(digest == hashlib.sha256((build/name).read_bytes()).hexdigest(), name)
    meta = read(online/"manifest.json")
    wanted = [(p, f) for p in probes(tiles, False)
              for f in (("none",*MUTANTS) if p.category=="directed" else ("none",))]
    require(meta["probes"] == [[p.category,p.name,p.backend,f] for p,f in wanted], "manifest")
    rows = records(online/"results.csv")
    require(len(rows) == len(wanted) == 836, "online trial count")
    pairs = {}
    for row,(probe, fault) in zip(rows,wanted):
        wd = online/probe.category/probe.name/probe.backend/fault
        require({k:str(v) for k,v in read(wd/"report.json").items()} == row, wd)
        require([row[k] for k in ("category","case","backend","fault","delivery","valid","rc")] ==
                [probe.category,probe.name,probe.backend,fault,"1","1","0"], wd)
        require((wd/"input.bin").read_bytes() == probe.data, wd)
        require((wd/"kernel.riscv").resolve() == online/str(probe.n)/"kernel.riscv", wd)
        ref = expected(probe.data, probe.n)
        exp = [[int(x,16) for x in line.split()] for line in (wd/"expectation.txt").read_text().splitlines()]
        require([a[2:] for a in exp] == ref, wd)
        log = (wd/"sim.log").read_text()
        events = (wd/"events.txt").read_text().splitlines()
        require(events[-1] == f'finish {probe.n} {row["checked"]} {sum(e.startswith("error ") for e in events)}', wd)
        require(len([e for e in events if e.startswith("write ")]) ==
                probe.n*32 + (fault=="duplicate") - (fault=="drop"), wd)
        q = [int(x,16) for x in re.search(r"^MATRIX_QUEUE (.*)$", log, re.M)[1].split() if x!="->"]
        require(q[:4] == [*ref[0][:2], 0xffffffff, 0], wd)
        change = q[:4]
        if fault == "layout":
            change[:2] = change[1::-1]
        elif fault in ("lsb","bit16","tail","mask"):
            change[{"tail":3,"mask":2}.get(fault,0)] ^= (65536 if fault=="bit16" else 1)
        require(change == q[4:], wd)
        require(bool(int(row["triggered"])) == (q[:4] != q[4:] or fault in ("duplicate","drop")), wd)
        require(bool(int(row["monitor"])) == any(e.startswith("error ") for e in events), wd)
        require(bool(int(row["gvm"])) == bool(re.search(r"GVM (ERROR|INTERNAL error|WARN)",log)), wd)
        require(len(re.findall("GVM retire: .*VFTTA_VV",log)) == int(row["retired"]), wd)
        blob = (wd/"result.bin").read_bytes()
        require(len(blob)==1024 and blob[:768]==probe.data and blob[896:]==probe.data[-128:], wd)
        require(bool(int(row["final"])) == (blob[768:832] != struct.pack("<16I", *ref[-1])), wd)
        require(bool(int(row["tail"])) == (blob[832:896] != bytes(64)), wd)
        if probe.original:
            require(blob == (probe.original/"result.bin").read_bytes(), wd)
        key = probe.category,probe.name,fault
        paired = {k:v for k,v in row.items() if k != "backend"}, blob
        if probe.backend == BACKENDS[0]:
            pairs[key] = paired
        else:
            require(pairs.pop(key) == paired, wd)
    require(not pairs, "unpaired")
    return rows


def table(rows):
    names = ("最低位翻转", "第 16 位翻转", "交换两个元素", "关闭写掩码", "高位线程数据翻转",
             "遗漏一次回调", "重复一次回调")
    results = []
    for name, mode in zip(names,MUTANTS):
        group = [r for r in rows if r["backend"]==BACKENDS[0] and r["fault"]==mode]
        require(len(group)==36, mode)
        fields = ("triggered","final","gvm","monitor")
        counts = [sum(int(r[f]) for r in group) for f in fields]
        results.append(" & ".join([name, *map(str,counts)]) + r" \\")
    return "\n".join(results)+"\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for opt in ("matrix","tiles","build","online","out"):
        p.add_argument(opt, type=Path)
    p.add_argument("--check-tex", type=Path)
    a = p.parse_args()
    a.out.mkdir()
    summary = native(a.matrix, a.tiles)
    rows = validate_online(a.tiles, a.build, a.online.resolve())
    summary["monitor_trials"] = len(rows)
    summary["paired_trials"] = len(rows)//2
    summary["tiles"] = {f:sum(int(r[f]) for r in rows if r["category"]=="tiles")
                        for f in ("dispatched","checked","monitor","gvm","final")}
    save(a.out/"audit.json", summary)
    body = table(rows)
    (a.out/"matrix-rows.tex").write_text(body)
    print(summary)
    print(body)
    if a.check_tex:
        source = [s.strip() for s in a.check_tex.read_text().splitlines()]
        require(all(s in source for s in body.splitlines()), "thesis table differs from raw trials")


if __name__ == "__main__":
    main()
