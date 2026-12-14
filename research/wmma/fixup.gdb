set pagination off
set confirm off
set debuginfod enabled off
set breakpoint pending on
set $hits = 0
break gvmref_set_warp_single_vreg
commands
silent
set $hits = $hits + 1
continue
end
run
info breakpoints
printf "FIXUP_CALLS=%d\n", $hits
