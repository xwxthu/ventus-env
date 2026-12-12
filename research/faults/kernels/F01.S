#ifndef SHIFT
#define SHIFT 3
#endif
.text
.globl probe
.type probe,@function
probe:
  lw t0,0(a0)
  srai t1,t0,SHIFT
  sw t1,128(a0)
  ret
