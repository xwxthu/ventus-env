// One 32-thread warp. Probe both LSU paths and preserve guards around writes.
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
  lw t1,0(a0)
  lw t2,4(a0)
  li t3,0x70000000
#ifdef NARROW
  sh t1,128(a0)
  sb t2,132(a0)
#elif !defined(NO_SW)
.globl target
target:
  sw t1,128(a0)
  sw t2,12(t3)
  lw t4,12(t3)
  sw t4,136(a0)
#ifdef OVERWRITE
  sw t1,128(a0)     // Erase the first fault from the final memory image.
#else
  sw t1,140(a0)
#endif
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
