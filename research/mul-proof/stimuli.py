"""RV32M, VV and VX operands. This testbench drives logical register values, not post-swap inputs."""
from collections import namedtuple
from itertools import product
from random import Random

MASK = 0xffffffff
EDGE = [0,1,2,4,0x7f,0x80,0x7fff,0x8000,0x10000,0x7ffffffe,0x7fffffff,
        0x80000000,0x80000001,0xfffffffe,0xffffffff,0x55555555]
MODES = ("x","vv","vx")
OPS = ("MUL","MULH","MULHU","MULHSU")
SEED = 202612156
PHASES = ("directed","edge","burst","random")
Item = namedtuple("Item", "tag mode op inst x y mask")
Frame = namedtuple("Frame", "reset offer rx rv q0 q1 qx qv ready enabled advancing")


def opcode(mode, op):
    # x3/v3 <- x1/v1 and x2/v2. A mask is supplied separately for each vector transaction.
    regs = (3<<7) | (1<<15) | (2<<20)
    k = OPS.index(op)
    if mode == "x":
        return (1<<25) | regs | ([0,1,3,2][k]<<12) | 0x33
    return ([37,39,36,38][k]<<26) | regs | ((2 if mode=="vv" else 6)<<12) | 0x57


def sign(x):
    return x-(1<<32) if x>>31 else x


def raw_product(item, lane=0):
    a,b = item.x[lane],item.y[lane]
    lhs = sign(a) if item.op in ("MULH","MULHSU") else a
    rhs = sign(b) if item.op == "MULH" else b
    return lhs, rhs, (lhs*rhs) % (1<<66)


def expected(item, lane):
    z = raw_product(item,lane)[2]
    return (z if item.op=="MUL" else z>>32) & MASK


def pack(values):
    return sum(x<<(32*i) for i,x in enumerate(values))


def stimulus(phase):
    rng=Random(SEED+PHASES.index(phase))
    specs=[]
    if phase=="directed":
        for x,y in [(0xfffffffe,3),(3,0xfffffffe)]:
            specs.extend((m,"MULHSU",x,y) for m in MODES)
    else:
        for k,(x,y) in enumerate(product(EDGE,repeat=2)):
            perm=list(product(MODES,OPS))
            rng.shuffle(perm)
            specs.extend((m,op,x,y) for m,op in perm)
    rows=[]
    for j,(mode,op,x,y) in enumerate(specs,1):
        if phase in ("burst","random"):
            x,y = rng.getrandbits(32),rng.getrandbits(32)
        u = [x]+[rng.getrandbits(32) for _ in range(31)]
        v = [y]*32 if mode=="vx" else [y]+[rng.getrandbits(32) for _ in range(31)]
        if mode=="x":
            u,v = [x]*32,[y]*32
        mask = 1 if mode=="x" else MASK if phase in ("edge","directed") else rng.getrandbits(32)
        rows.append(Item(j,mode,op,opcode(mode,op),u,v,mask))
    return rows


def schedule(phase, transactions):
    """Cycle model for the two elastic stages followed by two independent one-entry FIFOs."""
    rng=Random(SEED+100+PHASES.index(phase))
    offer=q0=q1=qx=qv=None
    next_id=t=0
    yield Frame(True,None,1,1,None,None,None,None,True,False,True)
    while next_id<len(transactions) or any((offer,q0,q1,qx,qv)):
        if offer is None and next_id<len(transactions) and (phase!="random" or rng.randrange(4)):
            offer=transactions[next_id]
            next_id+=1
        rx=rv=True
        if phase=="burst":
            rx=(t%29)>=9
            rv=(t%31)>=12
        if phase=="random":
            rx,rv=rng.randrange(5)>=2,rng.randrange(5)>=2
        pass_x=not qx or rx
        pass_v=not qv or rv
        advance=not q1 or (pass_x if q1.mode=="x" else pass_v)
        ready=not q0 or advance
        enabled=bool(offer and ready)
        yield Frame(False,offer,rx,rv,q0,q1,qx,qv,ready,enabled,advance)
        if pass_x:
            qx=q1 if q1 and q1.mode=="x" else None
        if pass_v:
            qv=q1 if q1 and q1.mode!="x" else None
        if advance:
            q1=q0
        if ready:
            q0=offer
            offer=None
        t+=1
        assert t<100000
    yield Frame(False,None,1,1,None,None,None,None,True,False,True)


def stimulus_line(frame):
    inp=frame.offer
    prefix=f"{int(frame.reset)} {int(bool(inp))} {int(frame.rx)} {int(frame.rv)}"
    if not inp:
        return prefix+" 0 0 0 0 0\n"
    u,v=pack(inp.x),pack(inp.y)
    # Input 1 holds rs1 or vs1. Input 2 holds rs2 or vs2.
    a,b=(u,v) if inp.mode=="x" else (v,u)
    return f"{prefix} {inp.tag:x} {inp.inst:08x} {inp.mask:08x} {a:0256x} {b:0256x}\n"
