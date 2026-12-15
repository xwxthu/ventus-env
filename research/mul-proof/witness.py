"""Single public scalar MULHSU observation, separate from the independent validation vectors."""
import argparse
from pathlib import Path
import subprocess
import json
from build import FIELDS


def execute(folder, exe):
    path = folder/"public"
    path.mkdir()
    empty = "0 0 1 1 0 0 0 0 0\n"
    data = "1 0 1 1 0 0 0 0 0\n" + "0 1 1 1 1 0220a1b3 1 fffffffe 3\n" + empty*4
    (path/"inputs.txt").write_text(data)
    with (path/"stdout.log").open("w") as f:
        subprocess.run([str(exe.resolve())],cwd=path,stdout=f,stderr=subprocess.STDOUT,check=True)
    rows = [dict(zip(FIELDS,[int(v,16) for v in l.split()[1:]],strict=True))
            for l in (path/"stdout.log").read_text().splitlines() if l.startswith("ROW ")]
    assert len(rows)==6
    _, inp, product, selected, write, drained = rows
    assert inp["fn"]==23 and inp["wxd"]==inp["ready"]==inp["ena"]==1
    assert product["v0"]==product["id0"]==selected["v1"]==selected["id1"]==write["x_valid"]==write["x_id"]==1
    assert not drained["x_valid"]
    table = ("cycle\tevent\tid\tfield\tvalue_hex\n"
             f"1\taccept\t1\talu_fn\t{inp['fn']:02x}\n"
             f"1\taccept\t1\tmulDataModule.io_a\t{inp['a_ext']:09x}\n"
             f"1\taccept\t1\tmulDataModule.io_b\t{inp['b_ext']:09x}\n"
             f"2\tproduct\t1\tr_alu_fn\t{product['op0']:02x}\n"
             f"2\tproduct\t1\tmulDataModule.io_result\t{product['product']:017x}\n"
             f"3\tarray_out\t1\tio_out_bits_result\t{selected['result']:08x}\n"
             f"4\tscalar_writeback\t1\tio_out_x_bits_wb_wxd_rd\t{write['x_result']:08x}\n")
    (path/"trace.tsv").write_text(table)
    print(table)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder",type=Path)
    ap.add_argument("exe",type=Path)
    args = ap.parse_args()
    execute(args.folder,args.exe)
