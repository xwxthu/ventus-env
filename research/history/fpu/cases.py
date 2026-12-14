"""Ventus H01 register-width controls and independent one-warp oracle."""
from dataclasses import dataclass
import struct


def raw(value):
    return struct.unpack("<I", struct.pack("<f", value))[0]


INPUTS = tuple((lane - 16) / 4 for lane in range(32))
WORDS = tuple(map(raw, INPUTS))
SENTINEL = (raw(-128.0),) * 32
ADD, MUL, XOR = "vfadd.vv", "vfmul.vv", "vxor.vv"
MATCH = {ADD: 0x1057, MUL: 0x90001057, XOR: 0x2C000057}


@dataclass(frozen=True)
class Case:
    vd: int
    observe: str = "alias"
    op: str = ADD
    plain: bool = False
    source: int = 2

    @property
    def low(self):
        return self.vd & 31

    @property
    def activates(self):
        return self.op in (ADD, MUL) and self.vd >= 32

    @property
    def insn(self):
        # vm=1, vs2=v2 (+optional prefix), vs1=v3
        return MATCH[self.op] | (1 << 25) | (2 << 20) | (3 << 15) | (self.low << 7)

    @property
    def prefix(self):
        return (self.vd >> 5) | ((self.source >> 5) << 6)

    @property
    def flags(self):
        dest = f"v{self.low}"
        watch = "v2" if self.observe == "unused" else dest
        args = [f"-DOP={self.op}", f"-DRD={dest}", f"-DOBSERVE={watch}"]
        args.append("-DNO_PREFIX" if self.plain else f"-DPREFIX={self.prefix}")
        if self.source == 34:
            args.append("-DHIGH_SOURCE")
        if self.observe == "overwrite":
            args.append("-DOVERWRITE")
        if self.observe == "direct" and self.vd >= 32:
            args.append(f"-DREAD_HIGH={(self.vd >> 5) << 6}")
        return args

    def writeback(self):
        if self.op == XOR:
            return tuple(x ^ raw(1.5) for x in WORDS)
        return tuple(raw(x + 1.5 if self.op == ADD else x * 1.5) for x in INPUTS)

    def output(self, regressed):
        if self.observe in ("unused", "overwrite"):
            return WORDS
        if self.observe == "direct":
            # A missing high-destination write may leave its scoreboard bit
            # pending. Do not invent a final value for a blocked consumer.
            return None if self.activates and regressed else self.writeback()
        if self.observe != "alias":
            raise ValueError(self.observe)
        return self.writeback() if self.activates and regressed else SENTINEL


CASES = {
    "low1": Case(1, "direct", plain=True),
    "low31": Case(31, "direct", plain=True),
    "zero_prefix": Case(1, "direct"),
    "source34": Case(1, "direct", source=34),
    "integer33": Case(33, "direct", XOR),
    "alias32": Case(32),
    "alias33": Case(33),
    "alias65": Case(65),
    "alias129": Case(129),
    "alias255": Case(255),
    "mul33": Case(33, op=MUL),
    "unused33": Case(33, "unused"),
    "overwrite33": Case(33, "overwrite"),
    "direct33": Case(33, "direct"),
}
DEFAULT = tuple(k for k in CASES if k != "direct33")
