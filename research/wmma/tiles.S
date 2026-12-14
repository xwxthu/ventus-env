# Inputs: two A[4,8] fragments, two transposed B[4,8] fragments, C and guard.
# Each thread writes one word. Only v8 lanes 0..15 hold a defined matrix element.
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
  vftta.vv v8,v6,v4
#if BLOCKS == 2
  vftta.vv v8,v7,v5
#endif
  li t0,768
  vadd.vx v1,v1,t0
  vsw12.v v8,0(v1)
  vsw12.v v9,128(v1)
  ret
