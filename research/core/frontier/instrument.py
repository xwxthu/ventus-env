"""Isolate three retirement strategies, limited to a straight-line integer kernel."""
from pathlib import Path
import subprocess
import difflib
import re
import json
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent/'store'))
from run import execute
from relink import digest, one

REV = '65b876e32dc7267c37a4e325203390ea76fcc37d'
MODES = {'gvm-no-cache': ('sim-verilator-nocache', 'nocache'),
         'gvm-with-cache': ('sim-verilator', 'withcache')}


def change(code, old, new):
    if code.count(old) != 1:
        raise RuntimeError(f"R9 instrumentation anchor is not unique: {old}")
    return code.replace(old, new)


def instrument(code):
    header = r"""
namespace frontier {
// Only the unmasked VADD.VI v1,v1,1 in the selected program.
constexpr uint32_t add = 0x0210b0d7;
const int mode = std::atoi(std::getenv("FRONTIER_MODE"));
const int target = std::atoi(std::getenv("FRONTIER_ID"));
bool gate(uint32_t insn) { return mode == 1 && insn == add; }
}
"""
    code = change(code, '#include <cstdlib>', '#include <cstdlib>\n'+header)
    code = change(code, 'd.done = 0;', '''d.done = 0;
    if (frontier::gate(item.insn)) d.care = true;
    if (item.insn == frontier::add)
      logger->debug("FRONTIER dispatch id={}", item.dispatch_id);''')
    code = change(code, '|| insn_it->second.care) {',
                  '|| insn_it->second.care != frontier::gate(item.second.insn)) {')
    code = change(code, 'insn_it->second.single_insn_cmp.dut_result.vreg_result.mask = item.second.wvd_mask;',
        '''insn_it->second.single_insn_cmp.dut_result.vreg_result.mask = item.second.wvd_mask;
          if (item.second.insn == frontier::add) {
            if (frontier::gate(item.second.insn)) insn_it->second.done = true;
            auto& v = insn_it->second.single_insn_cmp.dut_result.vreg_result.rd.at(11);
            const auto raw = v;
            if (item.second.dispatch_id == uint32_t(frontier::target)) v ^= 1u;
            logger->debug("FRONTIER write id={} raw={} value={}", item.second.dispatch_id, raw, v);
          }''')
    # Only advance over a white-listed prefix of the gap after the last completed gate.
    # Preserve the existing check for completed gates in the suffix and the barrier cut.
    code = change(code, '    // Only skip a blocking instruction', '''    else if (frontier::mode == 2 && !barriered && temp_retire_cnt) {
      auto next = insn_it_begin;
      std::advance(next, final_cnt);
      for (uint32_t j = 0; j < temp_retire_cnt && next != warp.second.insns.end(); ++j, ++next) {
        if (next->second.insn != frontier::add || !next->second.single_insn_cmp.care) break;
        ++final_cnt;
      }
    }
    // Only skip a blocking instruction''')
    code = change(code,'if (coverage) coverage->opcode(insnIt->second.insn).compared(',
                  '''if (insnIt->second.insn == frontier::add)
              logger->debug("FRONTIER result id={} status={}", insnIt->second.dispatch_id, int(insnIt->second.single_insn_cmp.cmp_pass));
            if (coverage) coverage->opcode(insnIt->second.insn).compared(''')
    return code


def link(base, overlay, ref, backend, env):
    stem, variant = MODES[backend]
    obj = one((overlay.parent/'gpgpu'/stem/'build/libVentusGVM').glob('*release*'))
    include = Path(one(re.findall(r"^VERILATOR_ROOT\s*=\s*(.*)$", (obj/'Vdut.mk').read_text(), re.M)))/'include'
    library = base/f'libVentusGVM-{variant}.so'
    src = REPO/'gpgpu'/stem
    code = subprocess.check_output(['git','-C',REPO/'gpgpu','show',f'{REV}:{stem}/gvm.cpp']).decode()
    modified = instrument(code)
    (base/'gvm.cpp').write_text(modified)
    (base/'change.diff').write_text(''.join(difflib.unified_diff(code.splitlines(True), modified.splitlines(True), 'original', 'frontier')))
    flags = "VERILATOR=1 VM_COVERAGE=0 VM_SC=0 VM_TIMING=0 VM_TRACE=1 VM_TRACE_FST=1 VM_TRACE_VCD=0 VM_TRACE_SAIF=0 VM_VPI=0"
    args = ["g++", "-std=c++20", "-O2", "-fPIC", "-fvisibility=hidden", "-faligned-new", "-fcf-protection=none",
            "-DSPDLOG_ACTIVE_LEVEL=SPDLOG_LEVEL_TRACE", "-DENABLE_GVM=1", "-Os", *("-D"+f for f in flags.split()),
            f"-I{obj}", f"-I{include}", f"-I{include}/vltstd", f"-I{src}", f"-I{REPO}/spike/gvmref"]
    if variant == 'withcache':
        args.append('-DVENTUS_RTL_MODEL_THREADS=8')
    # Link the replacement object before the static archive, so gvm.o in the archive is never extracted.
    objects = [obj/n for n in ("ventus_rtlsim.o", "libVdut.a", "libverilated.a")]
    commands = [args + ["-MMD","-c","gvm.cpp","-o","gvm.o"],
                ["g++","-shared","-Wl,-z,defs","-Wl,-Map,link.map","-o",library,"gvm.o",*objects,
                 "-lspdlog","-lfmt","-pthread","-lpthread","-lz","-latomic","-llz4",f"-L{ref}/lib","-lgvmref"]]
    (base/'commands.json').write_text(json.dumps(commands, default=str, indent=2))
    for cmd, name in zip(commands, ('compile','link')):
        execute(cmd,base,env,name+'.log',timeout=240)
    if 'libVdut.a(gvm.o)' in (base/'link.map').read_text():
        raise RuntimeError("Unexpected archive implementation")
    headers = [Path(p).resolve() for p in (base/'gvm.d').read_text().replace('\\\n',' ').split() if p.endswith(('.hpp','.h'))]
    for p in headers:
        if p.is_relative_to(REPO/'gpgpu') and not p.is_relative_to(overlay.parent):
            expected = subprocess.check_output(['git','-C',REPO/'gpgpu','show',f'{REV}:{p.relative_to(REPO/"gpgpu")}'])
            if p.read_bytes() != expected:
                raise ValueError(p)
    return {str(p):digest(p) for p in [*objects,*headers,library,base/'gvm.cpp',base/'gvm.o']}
