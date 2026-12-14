// Compare the same 32-lane wave on both cache configurations.
.text
.globl _start
.type _start,@function
_start:
  li t0,32
  vsetvli t0,t0,e32,m1,ta,ma
  csrr a0,0x803
  lw a0,4(a0)
.globl probe
.type probe,@function
probe:
#if defined(SPLIT)
  lw t1,0(a0)
  vid.v v1
  vmv.v.x v2,t1
  auipc t2,0
  setrpc zero,t2,24
  vbltu v1,v2,12
  vadd.vi v3,v1,1
  j reconverge
  vadd.vi v3,v1,2
reconverge:
  join x0,x0,0
  vadd.vi v4,v3,3
  vsll.vi v5,v1,2
  vadd.vx v5,v5,a0
  vsw12.v v4,128(v5)
#elif defined(BARRIER)
  // One barrier PC, four generations. Round r uses disjoint words
  // [8*r,8*r+W) of LDS, avoiding races with reads of the previous round.
  csrr a1,0x805
  csrr a2,0x806
  csrr a3,0x801
  addi a3,a3,-1
  slli a4,a1,2
  addi a5,a1,1
  and a5,a5,a3
  slli a5,a5,2
  add a6,a2,a4
  add a7,a2,a5
  add a4,a0,a4
  addi a4,a4,128
  li t2,4
  li t3,0
round:
  add t4,t3,a1
  addi t4,t4,127
  sw t4,0(a6)
  // Unequal dynamic IDs at the same barrier PC.
  mv t5,a1
  beqz t5,arrive
skew:
  addi t5,t5,-1
  bnez t5,skew
arrive:
  barrier x0,x0,0
  lw t6,0(a7)
  sw t6,0(a4)
  addi a4,a4,32
  addi a6,a6,32
  addi a7,a7,32
  addi t3,t3,8
  addi t2,t2,-1
  bnez t2,round
#elif defined(ATOMIC)
  li t2,99
  li t1,5
  .word 0x006523af  // amoadd.w t2,t1,(a0)
  sw t2,128(a0)
  lw t3,0(a0)
  sw t3,132(a0)
#else
#error Missing scenario
#endif
  endprg x0,x0,x0
1:
  j 1b
.section .tohost,"aw",@progbits
.balign 64
.globl tohost
tohost: .dword 0
.balign 64
.globl fromhost
fromhost: .dword 0
