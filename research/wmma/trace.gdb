set pagination off
set confirm off
set debuginfod enabled off
set breakpoint pending on
break rv32i_c_fldsp
break rv32i_mma_m8n8k16
run
bt 3
p/x (unsigned int)pc
