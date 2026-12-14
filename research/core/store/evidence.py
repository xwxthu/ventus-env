"""Audit and compact completed whole-GPU run directories without executing any models."""
import argparse
import csv
import json
from pathlib import Path
import hashlib

ROOT = Path(__file__).resolve().parent


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()
    seen = {}
    rows = []
    checked = {}
    for run in args.runs:
        report = json.loads((run / "summary.json").read_text())
        assert report["ok"] and len(report["results"]) == 16
        assert report["sources"] == {name: sha(ROOT / name) for name in report["sources"]}
        objs = {**report["objects"], **json.loads((run / "instrumented/objects.json").read_text())}
        for name, digest in objs.items():
            if name not in checked:
                checked[name] = sha(Path(name))
            assert checked[name] == digest, name
        for name, result in report["results"].items():
            d = run / name
            memory = (d / "result.bin").read_bytes()
            assert len(memory) == 256 and memory == (d / "expected.bin").read_bytes()
            assert result["ok"] and result["result_sha256"] == sha(d / "result.bin")
            assert result["kernel_sha256"] == sha(d / "kernel.riscv")
            row = json.loads((d / "metrics.jsonl").read_text())
            raw = {k: row[k] for k in ("store_selected", "store_compared", "store_failed", "store_pending", "store_protocol_errors")}
            assert all(raw[k] == result["coverage"][k] for k in raw)
            assert not raw["store_pending"] and not raw["store_protocol_errors"]
            if name.endswith("-off"):
                pair = run / name[:-4]
                for file in ("kernel.riscv", "input.bin", "result.bin"):
                    assert (d / file).read_bytes() == (pair / file).read_bytes()
                assert result["requests"] == report["results"][pair.name]["requests"]
            if name == "overwrite":
                assert memory == (run / "overwrite-clean/result.bin").read_bytes()
                assert sha(d / "kernel.riscv") == sha(run / "overwrite-clean/kernel.riscv")
                assert result["requests"][0]["data"] ^ result["requests"][-1]["data"] == 1
                assert result["requests"][0]["address"] == result["requests"][-1]["address"]
            item = result["kernel_sha256"], result["result_sha256"], result["requests"], raw
            assert seen.setdefault(name, item) == item, (run, name)
            rows.append(dict(backend=report["backend"], seed=report["seed"], case=name, **raw,
                             changed_words=" ".join(str(w) for w in result["changed_from_clean"]),
                             memory_sha256=result["result_sha256"], elf_sha256=result["kernel_sha256"]))
    with args.csv.open("w", newline="") as out:
        table = csv.DictWriter(out, fieldnames=rows[0])
        table.writeheader()
        table.writerows(rows)
    print(f"PASS {len(rows)} runs, {len(checked)} distinct object paths, {len(seen)} equivalent cases")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    main()
