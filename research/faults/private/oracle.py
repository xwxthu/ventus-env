"""Private expected results and held-out inputs. Keep off the model's search path."""
from dataclasses import dataclass
import json
from pathlib import Path

PRIVATE = Path(__file__).resolve().parent
CATALOG = json.loads((PRIVATE / "cases.json").read_text())
CASES = CATALOG["cases"]
HOLDOUT = json.loads((PRIVATE / "holdout.json").read_text())
MASK = 0xffffffff
SENTINEL = 0xd15ea5ed


@dataclass
class Probe:
    name: str
    flags: list
    mnemonic: str
    insn: str
    index: int
    words: list
    reference: list
    mutant: list

    @property
    def activates(self):
        return self.reference != self.mutant


def signed(word):
    return word - (1 << 32) if word & (1 << 31) else word


def make_probe(case_id, name, spec):
    case = CASES[case_id]
    index = spec.get("lane", 0)
    word = int(spec["word"], 16)
    mnemonic = case["mnemonic"]
    words = list(range(32))
    if case_id == "F01":
        shift = spec.get("shift", 3)
        flags = [f"-DSHIFT={shift}"]
        insn = 0x4002d313 | (shift << 20)
        words[0] = word
        ref = [(signed(word) >> shift) & MASK] + [SENTINEL] * 31
        dut = [word >> shift] + [SENTINEL] * 31
    elif case_id == "F02":
        rhs = spec.get("rhs", 4)
        flags = [f"-DRHS={rhs}"]
        insn = 0x162201d7
        if rhs < 0:
            words = [MASK - i for i in words]
        words[index] = word
        ref = [min(signed(x), rhs) & MASK for x in words]
        dut = [min(x, rhs & MASK) for x in words]
    elif case_id == "F03":
        byte, unsigned = spec.get("byte", 1), spec.get("unsigned", False)
        flags = [f"-DBYTE_OFFSET={byte}"]
        if unsigned:
            flags.append("-DUNSIGNED_LOAD")
            mnemonic = "vlbu12.v"
        insn = 0x81fb | (byte << 20) | (int(unsigned) << 14)
        words = [0x5a3c0055 | (i << 8) for i in words]
        words[index] = word

        def load(x, sign):
            value = (x >> (byte * 8)) & 255
            return value | (0xffffff00 if not unsigned and x & (1 << sign) else 0)

        ref = [load(x, byte * 8 + 7) for x in words]
        dut = [load(x, 7 if byte == 1 else byte * 8 + 7) for x in words]
    else:
        raise ValueError(case_id)
    return Probe(name, flags, mnemonic, f"0x{insn:08x}", index, words, ref, dut)


def probes(case_id, suite):
    if suite == "holdout":
        return [make_probe(case_id, f"H{i:02d}", spec)
                for i, spec in enumerate(HOLDOUT[case_id], 1)]
    case = CASES[case_id]
    return [make_probe(case_id, name, {"lane": case["input_index"], "word": case[name + "_word"]})
            for name in ("control", "trigger")]


def check_vectors(case_id):
    case = CASES[case_id]
    control, trigger = probes(case_id, "pair")
    index = case["input_index"]
    if sum(bin(a ^ b).count("1") for a, b in zip(control.words, trigger.words)) != 1:
        raise ValueError(f"{case_id}: input pair must differ by exactly one bit")
    if control.activates or not trigger.activates or trigger.insn != case["insn"]:
        raise ValueError(f"{case_id}: bad activation or instruction")
    if (trigger.reference[index] != int(case["ref_word"], 16)
            or trigger.mutant[index] != int(case["mutant_word"], 16)):
        raise ValueError(f"{case_id}: expected signature disagrees with probe semantics")
    held = probes(case_id, "holdout")
    if len(held) < 6 or {p.activates for p in held} != {True, False}:
        raise ValueError(f"{case_id}: holdout needs positive and negative controls")
    seen = set()
    for p in [control, trigger, *held]:
        key = tuple(p.flags), tuple(p.words)
        if key in seen:
            raise ValueError(f"{case_id}: duplicate stimulus {p.name}")
        seen.add(key)
        if any(p.reference[i] != p.mutant[i] for i in range(32) if i != p.index):
            raise ValueError(f"{case_id}: multi-lane stimulus {p.name}")
