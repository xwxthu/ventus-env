# All 64 LLVM shapes, layouts and types. Read operands from ELF .rodata,
# reserving the whole 1024-byte argument buffer for v12..v19 and guards.
.text
.globl probe
.type probe,@function
probe:
  vid.v v1
  vsll.vi v1,v1,2
  la t0,operands
  vadd.vx v2,v1,t0
  vadd.vx v1,v1,a0
  vlw12.v v4,0(v2)
  vlw12.v v5,128(v2)
  vlw12.v v6,256(v2)
  vlw12.v v7,384(v2)
  vlw12.v v8,512(v2)
  vlw12.v v9,640(v2)
  vlw12.v v10,768(v2)
  vlw12.v v11,896(v2)
  vlw12.v v12,1024(v2)
  vlw12.v v13,1152(v2)
  vlw12.v v14,1280(v2)
  vlw12.v v15,1408(v2)
  vlw12.v v16,1536(v2)
  vlw12.v v17,1664(v2)
  vlw12.v v18,1792(v2)
  vlw12.v v19,1920(v2)
.globl matrix_op
matrix_op:
  OP v12,v4,v8
  vsw12.v v12,0(v1)
  vsw12.v v13,128(v1)
  vsw12.v v14,256(v1)
  vsw12.v v15,384(v1)
  vsw12.v v16,512(v1)
  vsw12.v v17,640(v1)
  vsw12.v v18,768(v1)
  vsw12.v v19,896(v1)
  ret
.section .rodata
.balign 128
operands:
  .incbin "operands.bin"
