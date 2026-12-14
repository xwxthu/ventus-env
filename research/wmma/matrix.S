.text
.globl probe
.type probe,@function
probe:
  vid.v v1
  vsll.vi v1,v1,2
  vadd.vx v1,v1,a0
  vlw12.v v4,0(v1)
  vlw12.v v5,128(v1)
  vlw12.v v6,256(v1)
  vlw12.v v7,384(v1)
  vlw12.v v8,512(v1)
  vlw12.v v9,640(v1)
#ifdef WARM_RVC
  li t0,1
  .2byte 0x0286   # c.slli t0,1
  .2byte 0x0001   # c.nop
#endif
#ifdef PARTIAL
  li t0,31
  vsetvli t0,t0,e32,m1,ta,ma
#endif
.globl matrix_op
matrix_op:
#ifdef INVALID
  .word INVALID
#elif defined(LEGACY)
  vftta.vv v8,v6,v4
#else
  OP v8,v4,v6
#endif
  li t0,768
  vadd.vx v1,v1,t0
  vsw12.v v8,0(v1)
  vsw12.v v9,128(v1)
  ret
