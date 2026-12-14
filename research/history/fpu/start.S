# One warp, no stack. CSR_KNL points to the
# descriptor prepared by loader.cc. Both RTL and Spike enter at _start.
.text
.globl _start
.type _start,@function
_start:
  li t0,32
  vsetvli t0,t0,e32,m1,ta,ma
  li t0,0x2000
  csrrs x0,mstatus,t0  # Enable FP on Spike, no GPR destination.
  csrr a0,0x803
  lw a0,4(a0)
  jal ra,probe
  endprg x0,x0,x0

# The Spike host-target interface requires these symbols and a completion
# store. Ventus RTL stops the warp at endprg.
  la t0,tohost
  li t1,1
  sw t1,0(t0)
1:
  j 1b

.section .tohost,"aw",@progbits
.balign 64
.globl tohost
tohost: .dword 0
.balign 64
.globl fromhost
fromhost: .dword 0
