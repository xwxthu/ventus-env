"""Ventus port models and location-specific, reversible edit alphabets."""
import re
import random

I, J, S, R = NAMES = ("ImmGen", "ShiftRightJam", "ShiftBoard", "RRPriorityEncoder")
WIDTH = {I:43, J:58, S:3, R:10}
TAPS = "{dut.taps_3,dut.taps_2,dut.taps_1,dut.taps_0}"
STATE = {I:"1'b0", J:"1'b0", S:TAPS, R:"dut.last"}
SIGNALS = {I:"_GEN _out_T_3 _out_T_9 _GEN_0", J:"exceed_max_shift _sticky_mask_T",
           S:"_io_empty_T _io_empty_T_1", R:"in _shift_T _in_RR_T _in_RR_T_3 _in_RR_T_4"}
SPECS = {
I:"x={inst[31:0],sel[3:0],imm_ext[6:0]}, y=out[31:0]. RISC-V I,S,B,U,J immediates for sel 0,1,2,3,5 respectively. 4 sign-extends inst[24:20]. 6 sign-extends {ext[5:0],inst[19:15]} if ext[6], else sign-extends inst[19:15]. 7 zero-extends inst[19:15]. 8 sign-extends {inst[30:25],inst[11:7]}. 9 sign-extends inst[30:20]. Other selections are like I with bit 0 cleared.",
J:"x={in[49:0],shamt[7:0]}, y={out[49:0],sticky}. Unsigned shift right with zero fill. Sticky is 1 iff any discarded bit was 1, including shifts >= 50.",
S:"x={reset,left,right}, y={full,empty} sampled before the rising edge. Start after a synchronous reset to count 0. Count saturates at 0 and 4. Left alone increments, right alone decrements, otherwise hold. Full indicates current count 4. Empty predicts zero count after applying left/right. Synchronous reset forces the next count to zero independently of these outputs. State bits are a unary count (low bits set).",
R:"x={reset,in[7:0],out_ready}, y={out_valid,out_bits[2:0]} sampled before the rising edge. Start after synchronous reset to last=7. Grant the first requesting index cyclically starting at (last+1) mod 8. Valid iff any request. Idle index 0. Update last to the granted index on valid and ready; otherwise hold. Synchronous reset overrides the update."}


def sx(n, k):
    return ((n ^ (1 << (k-1))) - (1 << (k-1))) & 0xffffffff


def step(m, x, q=0):
    if m == I:
        a, s, e = x >> 11, (x >> 7) & 15, x & 127
        b = (a >> 7) & 31
        data = {0:(a>>20,12), 1:(a>>25<<5 | b,12),
                2:((a>>31)<<12 | (b&1)<<11 | (a>>25&63)<<5 | (b&30),13),
                3:(a&0xfffff000,32), 4:(a>>20&31,5),
                5:((a>>31)<<20 | (a&0xff000) | (a>>20&1)<<11 | (a>>20&2046),21),
                6:(((e&63)<<5 if e&64 else 0) | (a>>15&31),11 if e&64 else 5),
                7:(a>>15&31,6), 8:((a>>25&63)<<5 | b,11), 9:(a>>20&2047,11)}
        return sx(*data.get(s,(a>>21<<1,12))), 0
    if m == J:
        a, d = x >> 8, x & 255
        return (a >> d)*2 + int((a >> d) << d != a), 0
    if m == S:
        n = q.bit_count()
        nxt = min(4, max(0, n+(x>>1&1)-(x&1)))
        return 2*(n==4)+(nxt==0), 0 if x&4 else (1<<nxt)-1
    mask = (x >> 1) & 255
    idx = next(((q+j)%8 for j in range(1,9) if (mask >> ((q+j)%8))&1),0)
    return 8*int(mask!=0)+idx, 7 if x&512 else (idx if mask and x&1 else q)


def stimulus(m):
    rng = random.Random(17043)
    if m == I:
        v = [(rng.getrandbits(32)<<11)|(s<<7)|rng.randrange(128)
             for s in [0,6,2,1,8,9,7,4,5,3,10,6,2,5,0,6]*3]+[(6<<7)|96]
    if m == J:
        v = [(a<<8)+d for a,d in [(0x310012340000,0),(0x10000010000,5),
              (2,1),(1,1),(1<<49,49),(0,64),(1,64),(0x302,2),(0,0),
              (1<<48,49),(1<<49,50),(17,4),(0,255),(4,3),(3,2),(64,6)]]
    if m == S:
        v = [0,3,2,0,2,2,2,2,3,1,1,1,0,1,1,2,2,4,0,2,3,1,2,0]
    if m == R:
        v = [2*mask+r for mask,r in [(0,1),(17,0),(255,1),(255,1),(0,0),(129,1),
             (9,1),(130,0),(130,1),(4,1),(4,1),(8,1),(32,1),(128,1),(64,1),
             (192,1),(3,1),(64,0),(255,1),(0,1),(12,1),(66,1),(82,1),(0,0)]]
    h = [rng.getrandbits(WIDTH[m]) for _ in range(1024)]
    if m == J:
        h += [(a<<8)|d for d in range(256) for a in [0,1,1<<49,(1<<50)-1]]
    if m in (S,R):
        h = [x if j%19==18 else x & ((1<<(WIDTH[m]-1))-1) for j,x in enumerate(h)]
    return v,h


def sites(m, src):
    # The span is selected once on the unmodified source. All candidate edits
    # toggle exactly one of the same binary options in the presented circuit.
    result = []
    def add(anchor, old, new, occ=0, inner=0):
        found = [a.start() for a in re.finditer(re.escape(anchor),src)]
        start = found[occ]+[a.start() for a in re.finditer(re.escape(old),anchor)][inner]
        assert src[start:start+len(old)] == old
        result.append((start,old,new))
    if m == I:
        for a,b,c in [('io_imm_ext[6]','6','5'),('io_inst[19]','19','18'),
             ("io_sel == 4'h0","4'h0","4'h1"), ('io_inst[7]','7','8'),
             ('io_inst[30:25]','30:25','29:24'),("io_sel == 4'h1","4'h1","4'h2"),
             ('io_inst[20]','20','21'),("io_sel == 4'h5","4'h5","4'h3"),
             ('io_inst[30]','30','31'), ("io_sel == 4'h6","4'h6","4'h7"),
             ('_GEN[5]','5','4'),('io_inst[24]','24','23')]:
            add(a,b,c)
    if m == J:
        for a,b,c in [("8'h32","8'h32","8'h30"),(" > "," > "," < "),("64'h1","64'h1","64'h2"),
              (" << ","<<",">>"),("io_shamt[5:0]","5:0","6:1"),
              ("50'h0","50'h0","50'h1"),("io_in >>",">>","<<"),
              ("= |(io_in","|","&"),('io_in &','&','|'),(' - ','-','+'),
              ("50'h1 |","50'h1","50'h0"),('| {50','|','&')]:
            add(a,b,c)
    if m == S:
        add('io_left ^ io_right','^','|')
        add('io_left | taps_1','|','&')
        add('io_left | taps_1','taps_1','taps_0')
        for j in (1,2):
            add(f'taps_{j} <= io_left','io_left','io_right')
            add(f'? taps_{j-1} :',f'taps_{j-1}',f'taps_{j}')
            add(f': taps_{j+1};',f'taps_{j+1}',f'taps_{j}')
        add('io_left & taps_2','&','|')
        add('io_full = taps_3','taps_3','taps_2')
        add(': taps_0);','taps_0','taps_1')
    if m == R:
        for a,b,c in [('last +','+','-'),("last + 3'h1","3'h1","3'h0"),
            ('in >>','>>','<<'),('<< 4','<<','>>'), ("4'h8","4'h8","4'h7"),
            ('_in_RR_T[6:0] |','|','&'),("last <= 3'h7","3'h7","3'h0"),
            ('io_out_ready &','&','|'),('io_out_valid = |','|','&')]:
            add(a,b,c)
        add('_in_RR_T_4[0]','0','1')
        add("_in_RR_T_4[1]",'1','2',1)
        add(' + _shift_T','+','-',1)
    assert len(result)==12
    for (s,o,_),(t,_,_) in zip(sorted(result),sorted(result)[1:]):
        assert s+len(o)<=t
    return result


def change(s, edits, indices):
    for i in sorted(indices,key=lambda j:edits[j][0],reverse=True):
        p,a,b = edits[i]
        s=s[:p]+b+s[p+len(a):]
    return s
