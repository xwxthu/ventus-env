# One warp. v10[lane] = base + 4*lane. v2 holds input, v3 holds +1.5.
# Initialize the low alias to -128. This is not a floating point tolerance test.
.text
.globl probe
.type probe,@function
probe:
  vid.v v10
  vsll.vi v10,v10,2
  vadd.vx v10,v10,a0
  vlw12.v v2,0(v10)
  li t0,0x3fc00000
  vmv.v.x v3,t0
  li t0,0xc3000000
  vmv.v.x RD,t0
#ifdef HIGH_SOURCE
  regext x0,x0,1
  vadd.vi v2,v2,0             # v34 = v2
  vmv.v.x v2,t0               # poison the unextended source
#endif
#ifndef NO_PREFIX
  regext x0,x0,PREFIX
#endif
.globl subject
subject:
  OP RD,v2,v3
# Avoid reading the low alias before the untracked write can reach it.
# A dependent chain leaves the address unchanged and avoids RAW on high vd.
  li t1,0
  .rept 16
  addi t1,t1,1
  .endr
#ifdef OVERWRITE
  vadd.vi RD,v2,0
#endif
#ifdef READ_HIGH
  regext x0,x0,READ_HIGH
#endif
  vsw12.v OBSERVE,128(v10)
  ret
