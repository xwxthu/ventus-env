# One 32-lane warp. Capture traps in the first 4 words of the output
# to distinguish illegal instructions from a timeout in the Spike driver.
.text
.globl _start
.type _start,@function
_start:
  li t0,32
  vsetvli t0,t0,e32,m1,ta,ma
  csrr a0,0x803
  lw a0,4(a0)
  la t0,trap
  csrw mtvec,t0
  jal ra,probe
done:
  endprg x0,x0,x0
  la t0,tohost
  li t1,1
  sw t1,0(t0)
1:
  j 1b
.balign 4
trap:
  li t0,0x74726170
  sw t0,768(a0)
  csrr t0,mcause
  sw t0,772(a0)
  csrr t0,mepc
  sw t0,776(a0)
  csrr t0,mtval
  sw t0,780(a0)
  j done

.section .tohost,"aw",@progbits
.balign 64
.globl tohost
tohost: .dword 0
.balign 64
.globl fromhost
fromhost: .dword 0
