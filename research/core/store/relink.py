"""Link test-only eval and read-only DPI wrappers against an existing release GVM model."""

import argparse
import hashlib
from pathlib import Path
import json
import re
import subprocess

HERE = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def one(items):
    (item,) = items
    return item


def relink(overlay, ref, backend, out, compile_only=False):
    prefix = "sim-verilator" + ("-nocache" if backend == "gvm-no-cache" else "")
    model = overlay.parent / "gpgpu" / prefix / "build/libVentusGVM"
    obj = one(p.parent for p in model.glob("*/Vdut.mk") if "release" in p.parent.name)
    variant = "nocache" if backend == "gvm-no-cache" else "withcache"
    soname = f"libVentusGVM-{variant}.so"
    out.mkdir(parents=True)
    (out / "lib").mkdir()
    args = {
        "PC": "ctrl_spike_info_pc",
        "INST": "ctrl_spike_info_inst",
        "DISPATCH": "ctrl_spike_info_dispatch_id",
        "SRC3": "in3_0",
        "SRC2": "in2_0",
        "SRC1": "in1_0",
        "WIDTH": "ctrl_mem_whb",
    }
    found = {}
    for path in obj.glob("Vdut*.h"):
        text = path.read_text()
        if "AddrCalc__DOT__reg_save_in3_0;" in text:
            found[path] = text
    header = one(found)
    signals = {}
    for name, suffix in args.items():
        pattern = r"(\b__PVT__\w*AddrCalc__DOT__reg_save_" + suffix + ");"
        signals[name] = one(re.findall(pattern, found[header]))
    (out / "signals.inc").write_text("".join(f"#define {k} {v}\n" for k, v in signals.items()))
    syms = (obj / "Vdut__Syms.h").read_text()
    instances = re.findall(r"\b" + header.stem + r"\s+(TOP\w*);", syms)
    if not instances:
        raise RuntimeError(f"No {header.stem} instance in Verilator model")
    (out / "instances.inc").write_text(
        "".join(f"if (!injected) maybe_force(syms->{i});\n" for i in instances)
    )
    mk = (obj / "Vdut.mk").read_text()
    include = Path(one(re.findall(r"^VERILATOR_ROOT\s*=\s*(.*)$", mk, re.M))) / "include"
    flags = "VERILATOR=1 VM_COVERAGE=0 VM_SC=0 VM_TIMING=0 VM_TRACE=1 VM_TRACE_FST=1 VM_TRACE_VCD=0 VM_TRACE_SAIF=0 VM_VPI=0"
    cc = [
        "c++",
        "-std=c++20",
        "-O2",
        "-fPIC",
        "-fvisibility=hidden",
        "-I.",
        f"-I{obj}",
        f"-I{include}",
        f"-I{include}/vltstd",
        *("-D" + x for x in flags.split()),
        "-c",
        HERE / "force.cc",
        "-o",
        "force.o",
    ]
    objs = [obj / name for name in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    ld = [
        "c++",
        "-shared",
        "-o",
        out / "lib" / soname,
        "-Wl,--wrap=_ZN4Vdut9eval_stepEv",
        "-Wl,--wrap=c_GvmDutScalarStore",
        "-Wl,-z,defs",
        "force.o",
        *objs,
        "-lspdlog",
        "-lfmt",
        "-pthread",
        "-lpthread",
        "-lz",
        "-latomic",
        "-llz4",
        f"-L{ref / 'lib'}",
        "-lgvmref",
        "-Wl,--enable-new-dtags",
        "-Wl,-rpath,$ORIGIN",
    ]
    with (out / "link.log").open("w") as log:
        for cmd in [cc] if compile_only else [cc, ld]:
            print(json.dumps(list(map(str, cmd))), file=log, flush=True)
            subprocess.run(cmd, cwd=out, check=True, timeout=180, stdout=log, stderr=log)
    if not compile_only:
        files = objs + [
            obj / "Vdut.mk",
            header,
            HERE / "force.cc",
            out / "force.o",
            out / "lib" / soname,
            overlay / "lib" / soname,
            ref / "lib/libgvmref.so",
        ]
        (out / "objects.json").write_text(json.dumps({str(p): digest(p) for p in files}, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--ref", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--backend", choices=["gvm-no-cache", "gvm-with-cache"], required=True)
    parser.add_argument("--compile-only", action="store_true")
    a = parser.parse_args()
    relink(a.overlay.resolve(), a.ref.resolve(), a.backend, a.out.resolve(), a.compile_only)
