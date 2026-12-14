// Each warp i atomically adds 2^i and 2^(i+3) to one shared word.
// The two additions surround a shift. Both store logs and x7 are read.
// TIES instead pairs +1 with -1 so that repeated values admit other orders.
.text
.globl _start
_start:
  li a0,0x90000000
  li t1,1
  csrr t3,0x805
#ifdef TIES
  nop
#else
  sll t1,t1,t3
#endif
  .word 0x006523af
#ifdef TIES
  li t1,-1
#else
  slli t1,t1,3
#endif
  .word 0x006523af
  lw t4,0(a0)
  endprg x0,x0,x0
.section .tohost,"aw",@progbits
.balign 8
.globl tohost
tohost: .dword 0
.globl fromhost
fromhost: .dword 0
