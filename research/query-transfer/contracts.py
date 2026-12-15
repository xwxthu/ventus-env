"""Port definitions and independent value functions. All integers are unsigned bit strings."""
from dataclasses import dataclass
from itertools import product
from random import Random


@dataclass(frozen=True)
class PortMap:
    module: str
    sha256: str
    inputs: tuple
    primary: tuple
    additional: tuple

    @property
    def width(self):
        return sum(w for name, w in self.inputs)

    @property
    def primary_width(self):
        return sum(w for name, w in self.primary)

    @property
    def total(self):
        return self.primary_width + sum(w for name, w in self.additional)

    @property
    def legal(self):
        return "(x[2:0] < 3'd5)" if self.module == "RoundingUnit" else "1'b1"

    def pack(self, args):
        return packed(args, self.inputs)

    def unpack(self, x):
        result = []
        for _, w in reversed(self.inputs):
            result.append(x & ((1 << w) - 1))
            x >>= w
        assert not x
        return tuple(reversed(result))

    def mask(self, ports):
        assert ports in ("all", "main")
        return (1 << (self.total if ports == "all" else self.primary_width)) - 1


def packed(args, ports):
    result = 0
    for data, (_, width) in zip(args, ports, strict=True):
        assert 0 <= data < (1 << width), (args, ports)
        result = (result << width) | int(data)
    return result


MAPS = {
    "C": PortMap("Classify", "a038616b07783e1db98666f90fd77ffd22600f234d819918bd9addb3b90e348f",
                 (("in", 32),),
                 (("isNaN", 1), ("isInf", 1), ("isSubnormal", 1), ("isZero", 1)),
                 (("isPosInf", 1), ("isSNaN", 1), ("isInfOrNaN", 1), ("isSubnormalOrZero", 1))),
    "R": PortMap("RoundingUnit", "aadc89e9a1f76115058cc894ccacc2a93c2a5b44cd318f8898aa54061cc736f0",
                 (("in", 23), ("roundIn", 1), ("stickyIn", 1), ("signIn", 1), ("rm", 3)),
                 (("out", 23),), (("inexact", 1), ("cout", 1))),
    "F": PortMap("FCMP", "debdec1dc54ae5569fd86fb520b1c27857e6d6ff66cecd788beac60a716727f1",
                 (("a", 32), ("b", 32)),
                 (("eq", 1), ("le", 1), ("lt", 1)), (("fflags", 5),)),
    "A": PortMap("Arbiter2_UInt32", "b5a099af268053236f5dfa917da1eb7281e0a533293a07ce8dde6718023f7f6b",
                 (("in_0_valid", 1), ("in_0_bits", 32), ("in_1_valid", 1), ("in_1_bits", 32),
                  ("out_ready", 1)),
                 (("out_valid", 1), ("out_bits", 32)), (("in_0_ready", 1), ("in_1_ready", 1))),
}


def nan(x):
    return (x & 0x7fffffff) > 0x7f800000


def snan(x):
    return nan(x) and not x & 0x400000


def order(x):
    # Among ordered values the unsigned magnitude already has the correct order.
    # Map the negative range onto negative integers and coalesce the signed zeros.
    return -(x & 0x7fffffff) if x >> 31 else x


def answer(key, v):
    spec = MAPS[key]
    args = spec.unpack(v)
    if key == "C":
        x, = args
        mag = x & 0x7fffffff
        row = (x == 0x7f800000, snan(x), mag >= 0x7f800000, mag < 0x800000,
               nan(x), mag == 0x7f800000, 0 < mag < 0x800000, mag == 0)
    elif key == "F":
        x, y = args
        ok = not (nan(x) or nan(y))
        a, b = order(x), order(y)
        row = (16 * (snan(x) or snan(y)), ok and a == b, ok and a <= b, ok and a < b)
    elif key == "R":
        x, r, s, neg, mode = args
        # The lost tail in quarter units represents zero, less than, exactly, or above half.
        tail = 2 * r + s
        inc = (tail > 2 or (tail == 2 and (x & 1)), False,
               neg and tail != 0, not neg and tail != 0, tail >= 2)[mode]
        carry, value = divmod(x + inc, 1 << 23)
        row = (tail != 0, carry, value)
    else:
        a, u, b, w, ready = args
        valid = a or b
        # The data bus has no specified value in idle cycles. Ready signals stay observable.
        row = (ready, ready and not a, valid, u if a else w if b else 0)
    return packed(row, spec.additional + spec.primary)


EDGE = [0, 0x80000000, 0x7f800000, 0xff800000, 0x7f800001, 0xffc00001, 1, 0x807fffff,
        0x00800000, 0x80800000, 0x7f7fffff, 0xff7fffff, 0x3f800000, 0xbf800000,
        0x3f800001, 0xbf800001, 0x7fffff, 0x80000001, 0x7fbfffff, 0xff800001, 0x7fc00000]


def edges(k):
    if k == "C":
        return EDGE + [mask ^ (1 << i) for i in range(32)
                       for mask in (0, 0xffffffff, 0x7f800000, 0x800000)]
    if k == "F":
        return [MAPS[k].pack(row) for row in product(EDGE, repeat=2)]
    if k == "R":
        return [MAPS[k].pack(row) for row in product(
            (0, 1, 2, 3, 0x7ffffe, 0x7fffff, 0x555555, 0x2aaaaa), (0, 1), (0, 1), (0, 1), range(5))]
    return [MAPS[k].pack((v, a, w, b, r))
            for a, b in ((0, 1), (0xffffffff, 0), (0x55555555, 0xaaaaaaaa), (0, 0))
            for v, w, r in product((0, 1), repeat=3)]


def random_vectors(key, seed, n):
    spec = MAPS[key]
    rng = Random(seed)
    result = []
    while len(result) < n:
        x = rng.getrandbits(spec.width)
        if key != "R" or x % 8 < 5:
            result.append(x)
    return result


def stimuli(key, seed):
    # Shuffle the directed part explicitly so no specific encoding is always first.
    directed = list(dict.fromkeys(edges(key)))
    Random(seed).shuffle(directed)
    return list(dict.fromkeys(directed + random_vectors(key, seed + 1, 256)))


def guards(key):
    """Fixed 8 extra tests, independent of the ranked queries and their results."""
    if key == "C":
        return EDGE[:8]
    if key == "R":
        rows = [(0x7fffff, 1, 1, 0, 0), (0, 1, 0, 0, 0), (1, 1, 0, 1, 0),
                (0, 1, 1, 1, 1), (2, 0, 1, 1, 2), (3, 0, 1, 0, 3),
                (0x7ffffe, 1, 0, 0, 4), (0x7fffff, 0, 0, 1, 4)]
    elif key == "A":
        rows = [(a, 0x12345678, b, 0xaaaaaaaa, r) for a, b, r in product((0, 1), repeat=3)]
    else:
        rows = [(EDGE[a], EDGE[b]) for a, b in (
            (0, 1), (4, 0), (0, 19), (3, 2), (12, 12), (13, 15), (6, 8), (5, 0))]
    return [MAPS[key].pack(x) for x in rows]
