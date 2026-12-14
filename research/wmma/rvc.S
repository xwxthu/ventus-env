.text
.globl probe
.type probe,@function
probe:
  li t0,2
  li t1,3
.globl matrix_op
matrix_op:
  .2byte 0x0285   # c.addi t0,1
  .2byte 0x0286   # c.slli t0,1
  .2byte 0x839a   # c.mv t2,t1
  .2byte 0x929e   # c.add t0,t2
  sw t0,768(a0)
  ret
