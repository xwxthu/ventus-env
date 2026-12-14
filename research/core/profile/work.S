# One warp. For each 32-bit lane x, perform N rounds of
# t = x + lane + 1 (mod 2^32), x = t xor (t >> 7).
# The scalar loop counter and prologue do not depend on the input.
.text
.globl _start
.type _start,@function
_start:
  li t0,32
  vsetvli t0,t0,e32,m1,ta,ma
  csrr a0,0x803
  lw a0,4(a0)
  jal ra,probe
  endprg x0,x0,x0
.globl probe
.type probe,@function
probe:
  vid.v v1
  vsll.vi v2,v1,2
  vadd.vx v2,v2,a0
  vlw12.v v3,0(v2)
  vadd.vi v1,v1,1
  li t0,ROUNDS
again:
  vadd.vv v3,v3,v1
  vsrl.vi v4,v3,7
  vxor.vv v3,v3,v4
  addi t0,t0,-1
  bnez t0,again
  li t0,128
  vadd.vx v2,v2,t0
  vsw12.v v3,0(v2)
  ret
# The Spike host-target interface requires these symbols even in GVM.
.section .tohost,"aw",@progbits
.balign 64
.globl tohost
tohost: .dword 0
.balign 64
.globl fromhost
fromhost: .dword 0
