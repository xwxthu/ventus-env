"""Independent finite-matrix oracle. No code or result is imported from Spike."""
from dataclasses import dataclass
import struct


def bits(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def real(word):
    return struct.unpack("<f", struct.pack("<I", word))[0]


def fp32(x):
    return real(bits(x))


def half(x):
    return struct.unpack("<H", struct.pack("<e", x))[0]


def fp16(word):
    return struct.unpack("<e", struct.pack("<H", word))[0]


def convert(x, fmt):
    """Return storage bits and the value provided to the multiplier."""
    if fmt == "f16":
        word = half(x)
        return word, fp16(word)
    raw = bits(x)
    if fmt == "bf16":
        hi, lo = divmod(raw, 65536)
        word = hi + int(lo > 32768 or (lo == 32768 and hi % 2))
        return word, real(word << 16)
    if fmt == "tf32":
        return raw, real(raw & 0xffffe000)
    return raw, real(raw)


def pack(values, fmt):
    words = [convert(x, fmt)[0] for x in values]
    if fmt in ("f16", "bf16"):
        return [lo | (hi << 16) for lo, hi in zip(words[::2], words[1::2])]
    return words


def flatten(matrix, columns=False):
    return [x for row in (zip(*matrix) if columns else matrix) for x in row]


@dataclass(frozen=True)
class Tile:
    ab: str
    cd: str
    a_layout: str = "row"
    b_layout: str = "col"

    @property
    def legacy(self):
        return self.ab == "f32"

    @property
    def shape(self):
        # m, n, k in D[m,n] = A[m,k] * B[k,n] + C[m,n].
        return (4, 4, 8) if self.legacy else (8, 8, 8 if self.ab == "tf32" else 16)

    @property
    def name(self):
        if self.legacy:
            return "vftta.vv"
        m, n, k = self.shape
        return (f"mma.m{m}n{n}k{k}.{self.a_layout}.{self.b_layout}."
                f"{self.cd}.{self.ab}.{self.ab}.{self.cd}")

    @property
    def opcode(self):
        if self.legacy:
            return 0x0e62440b
        ty = {"tf32": 0, "f16": 1, "bf16": 2}[self.ab]
        return (ty << 28 | int(self.ab == "tf32") << 27 | 6 << 20 | 4 << 15 |
                int(self.a_layout == "col") << 14 | int(self.b_layout == "row") << 13 |
                int(self.cd == "f32") << 12 | 8 << 7 | 0x0a)


def matrices(tile, stimulus):
    m, n, k = tile.shape
    # Deliberately non-symmetric. Each accumulator has a distinct fractional tag.
    a = [[(3*i + 2*t + t*i + 1) % 7 - 3 for t in range(k)] for i in range(m)]
    b = [[(5*t + j + 2*j*t + 2) % 9 - 4 for j in range(n)] for t in range(k)]
    c = [[(i*n + j + 1) / 64 for j in range(n)] for i in range(m)]
    if stimulus == "exact":
        return a, b, c
    a = [[0] * k for _ in range(m)]
    b = [[0] * n for _ in range(k)]
    c = [[0] * n for _ in range(m)]
    if stimulus == "boundary":
        # Two ties differ only in the parity of the C mantissa's last bit.
        step = 2.0 ** (-10 if tile.cd == "f16" else -23)
        a[0][0], b[0][0], b[0][1] = step/2, 1, 1
        c[0][0], c[0][1] = 1, 1 + step
        a[-1][-1], b[-1][-1] = -2.0 ** -24, 1
        if tile.ab == "tf32":
            a[2][2], b[2][2] = 1 + 2.0 ** -12, 1
        return a, b, c
    if stimulus in ("cancel", "small"):
        y = 1.0 if stimulus == "cancel" else 2.0 ** -12
        a[0][:3] = [y * 2**24, y, -y * 2**24]
        for t in range(3):
            b[t][0] = 1
        return a, b, c
    raise ValueError(stimulus)


def vector(tile, stimulus):
    m, n, k = tile.shape
    a, b, c = matrices(tile, stimulus)
    # The second layout names a [n,k] fragment, i.e. B transposed.
    ap = pack(flatten(a, tile.a_layout == "col"), tile.ab)
    bp = pack(flatten(b, tile.b_layout == "row"), tile.ab)
    cp = pack(flatten(c), tile.cd)
    guard = 0x41234567
    data = [x for part in (ap, bp, cp) for x in part + [guard] * (64 - len(part))]
    assert len(data) == 192
    sequential, tree = [], []
    for i in range(m):
        for j in range(n):
            base = convert(c[i][j], tile.cd)[1]
            terms = [convert(a[i][t], tile.ab)[1] * convert(b[t][j], tile.ab)[1] for t in range(k)]
            # Every chosen product is exactly representable as binary32.
            assert all(fp32(x) == x for x in terms)
            value = base
            for term in terms:
                value = fp32(value + term)
            sequential.append(value)
            # Legacy hardware pairs the lower and upper halves at each stage.
            while len(terms) > 1:
                halfsize = len(terms) // 2
                terms = [fp32(x + y) for x, y in zip(terms[:halfsize], terms[halfsize:])]
            tree.append(fp32(terms[0] + base))
    reference = pack(sequential, tile.cd)
    hardware = pack(tree, tile.cd)
    if tile.legacy:
        # Record upper lanes separately. These are implementation observations,
        # not a portable ISA rule. v9 is a guard register in both cases.
        reference += list(range(23, 39)) + [guard] * 32
        hardware += [0] * 16 + [guard] * 32
    else:
        reference += [guard] * (64 - len(reference))
        hardware = None
    return data, reference, hardware
