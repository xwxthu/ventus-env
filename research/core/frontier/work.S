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
  vid.v v1
#if WAIT_LOAD
  lw t1,0(a0)
#else
  li t1,128
#endif
  .rept N
    vadd.vi v1,v1,1
#if INTERLEAVE
    addi t2,t1,1
#endif
  .endr
  add t1,t1,a0
  vid.v v2
  vsll.vi v2,v2,2
  vadd.vx v2,v2,t1
  vsw12.v v1,0(v2)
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
