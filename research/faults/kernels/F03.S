#ifndef BYTE_OFFSET
#define BYTE_OFFSET 1
#endif
.text
.globl probe
.type probe,@function
probe:
  vid.v v1
  vsll.vi v1,v1,2
  vadd.vx v1,v1,a0
#ifdef UNSIGNED_LOAD
  vlbu12.v v3,BYTE_OFFSET(v1)
#else
  vlb12.v v3,BYTE_OFFSET(v1)
#endif
  li t0,128
  vadd.vx v1,v1,t0
  vsw12.v v3,0(v1)
  ret
