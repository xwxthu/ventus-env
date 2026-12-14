# Two non-retirement-gating vector writes before ENDPRG.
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
  vadd.vi v2,v1,1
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
