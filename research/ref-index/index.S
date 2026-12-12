.text
.globl _start
_start:
  .word 0x02000e93  # li t4,32
  .word 0x0d0efed7  # vsetvli t4,t4,e32,m1,ta,ma
  .word 0x020000d7  # vadd.vv v1,v0,v0
  .word 0x0010200b  # regext: rd extension = 1
  .word 0x020000d7  # vadd.vv v33,v0,v0
  .word 0x0020300b  # regexti: rd extension = 2
  .word 0x020000d7  # vadd.vv v65,v0,v0
  .word 0x020000d7  # vadd.vv v1,v0,v0
  .word 0x00100093  # li x1,1. Final scalar retirement gate.
  .word 0x0000400b  # endprg
.section .tohost,"aw",@progbits
.balign 8
.global tohost
tohost: .dword 0
.global fromhost
fromhost: .dword 0
