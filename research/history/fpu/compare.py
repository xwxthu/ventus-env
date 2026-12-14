#!/usr/bin/env python3
"""Check a matched GVM run pair and summarize destination, memory and alarm counts."""
import argparse
import json
from pathlib import Path

from cases import CASES, DEFAULT


def check(condition, message):
    if not condition:
        raise ValueError(message)


def compare(legacy, fixed, clean=None, clean_fixed=None, rtl=None, spike=None, ablated=None):
    backend = legacy["backend"]
    check(backend in ("gvm", "gvm-no-cache"), "GVM reports required")
    variant = "nocache" if backend.endswith("-no-cache") else "withcache"
    so = f"libVentusGVM-{variant}.so"

    def rows(report, expect, comparator=None):
        check(report["ok"] and report["expect"] == expect, f"failed or wrong {expect} run")
        check(not comparator or report["comparator"] == comparator, f"need {comparator} comparator")
        for key in ("version", "backend", "seed", "source_sha256"):
            check(report[key] == legacy[key], f"different {key}")
        libs = dict(report["library_sha256"])
        libs.pop(so)
        baseline = dict(legacy["library_sha256"])
        baseline.pop(so)
        check(libs == baseline, "driver or reference changed")
        by_name = {r["case"]: r for r in report["results"]}
        check(len(by_name) == len(report["results"]) and set(by_name) == set(DEFAULT),
              "expected each default case exactly once")
        return by_name

    before = rows(legacy, "regressed", "legacy")
    after = rows(fixed, "regressed", "fixed")
    reference = rows(clean, "clean", "legacy") if clean else {}
    corrected = rows(clean_fixed, "clean", "fixed") if clean_fixed else {}
    mask_only = rows(ablated, "regressed", "mask-only") if ablated else {}
    if mask_only:
        check(ablated["library_sha256"][so] not in
              (legacy["library_sha256"][so], fixed["library_sha256"][so]), "ablation missing")
    controls = {}
    for mode, report in ((backend.replace("gvm", "rtl"), rtl), ("spike", spike)):
        if not report:
            continue
        check(report["backend"] == mode and report["ok"] and report["expect"] == "clean",
              f"invalid {mode} control")
        for field in ("version", "seed", "source_sha256"):
            check(report[field] == legacy[field], f"different {mode} {field}")
        check(report["library_sha256"]["libventus_driver.so"] ==
              legacy["library_sha256"]["libventus_driver.so"], f"different {mode} host driver")
        controls[mode] = {r["case"]: r for r in report["results"]}
        check(len(report["results"]) == len(DEFAULT) and set(controls[mode]) == set(DEFAULT),
              f"unexpected {mode} cases")
    check(reference or not (corrected or controls), "clean GVM reference required")
    check(legacy["library_sha256"][so] != fixed["library_sha256"][so], "identical GVM variants")
    result = {"controls": [], "visible": [], "hidden": [], "legacy_hits": 0, "fixed_hits": 0}
    if mask_only:
        result.update(mask_only_hits=0, mask_only_checks=0, fixed_checks=0)
    for name in DEFAULT:
        b, a, c = before[name], after[name], CASES[name]
        clean_rows = [group[name] for group in (reference, corrected) if group]
        cohort = [b, a] + clean_rows + ([mask_only[name]] if mask_only else [])
        extra = [group[name] for group in controls.values()]
        for field in ("kernel_sha256", "input_sha256", "pc", "insn", "vd"):
            check(all(r[field] == b[field] for r in cohort + extra), f"{name} changed {field}")
        for r in cohort:
            check(r["ok"] and r["mask_ok"] and r["data_ok"] and r["retired"] == 1,
                  f"{name} lacks writeback or retirement evidence")
        check(b["output_sha256"] == a["output_sha256"], f"{name} final memory changed")
        check(b["dut_vd"] == a["dut_vd"] == (c.low if c.activates else c.vd),
              f"{name} unexpected writeback target")
        check(not b["index_alarm"] and a["index_alarm"] == c.activates, f"{name} alarm mismatch")
        result["legacy_hits"] += int(b["index_alarm"])
        result["fixed_hits"] += int(a["index_alarm"])
        if mask_only:
            m = mask_only[name]
            check(m["output_sha256"] == b["output_sha256"] and m["dut_vd"] == b["dut_vd"],
                  f"{name} ablation changed simulator results")
            check(not m["index_alarm"] and m["coverage"]["failed"] == 0, f"{name} ablation alarm")
            for k, value in m["coverage"].items():
                if k not in ("passed", "failed"):
                    check(value == a["coverage"][k], f"{name} ablation changed {k}")
            result["mask_only_hits"] += int(m["index_alarm"])
            result["mask_only_checks"] += m["coverage"]["compared"]
            result["fixed_checks"] += a["coverage"]["compared"]
        visible = c.output(False) != c.output(True)
        if reference:
            original = reference[name]
            check((original["output_sha256"] != b["output_sha256"]) == visible,
                  f"{name} inconsistent baseline memory")
            check(original["dut_vd"] == c.vd and not original["index_alarm"],
                  f"{name} inconsistent baseline destination")
            for r in clean_rows + extra:
                check(r["ok"] and r["output_sha256"] == original["output_sha256"],
                      f"{name} clean result changed")
                check(r["dut_vd"] in (None, c.vd) and not r["index_alarm"],
                      f"{name} inconsistent clean writeback or diagnostic")
        group = "controls" if not c.activates else "visible" if visible else "hidden"
        result[group].append(name)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", type=Path, required=True)
    parser.add_argument("--fixed", type=Path, required=True)
    parser.add_argument("--clean", type=Path)
    parser.add_argument("--clean-fixed", type=Path)
    parser.add_argument("--rtl", type=Path)
    parser.add_argument("--spike", type=Path)
    parser.add_argument("--ablated", type=Path)
    args = parser.parse_args()
    data = [json.loads((p / "report.json").read_text()) if p else None
            for p in (args.legacy, args.fixed, args.clean, args.clean_fixed, args.rtl, args.spike, args.ablated)]
    print(json.dumps(compare(*data), indent=2))


if __name__ == "__main__":
    main()
