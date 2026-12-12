#ifndef RHS
#define RHS 4
#endif
.text
.globl probe
.type probe,@function
probe:
  vid.v v1
  vsll.vi v1,v1,2
  vadd.vx v1,v1,a0
  vlw12.v v2,0(v1)
  li t0,RHS
  vmv.v.x v4,t0
  vmin.vv v3,v2,v4
  li t0,128
  vadd.vx v1,v1,t0
  vsw12.v v3,0(v1)
  ret
