"""Wrap the unmodified generated decoder, multiplier lanes and scalar/vector output queues."""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import shutil
import subprocess

MODULES = ["InstrDecodeV2","vMULv2","ArrayMultiplier","ArrayMulDataModule_6","C22","C32",
           "C53","CSA3_2","Queue1_WriteScalarCtrl","Queue1_WriteVecCtrl2"]
FIELDS = ("ready fn reverse mul wxd wvd a_ext b_ext ena "
          "v0 id0 op0 product v1 id1 result r1 "
          "x_valid x_id x_result x_meta v_valid v_id v_result v_mask v_meta").split()


def testbench():
    wires = []
    for j in range(32):
        wires += [f".io_in_bits_in1_{j}(in1[{j}*32+:32])",f".io_in_bits_in2_{j}(in2[{j}*32+:32])",
                  f".io_in_bits_in3_{j}(32'h12345678)", f".io_in_bits_mask_{j}(mask[{j}])",
                  f".io_out_v_bits_wb_wvd_rd_{j}(v_result[{j}*32+:32])",
                  f".io_out_v_bits_wvd_mask_{j}(v_mask[{j}])"]
    fmt = " ".join(["%h"]*len(FIELDS))
    return """module Test;
  logic clock=0,reset,valid,rx,rv;
  logic [31:0] tag,inst,mask;
  logic [1023:0] in1,in2;
  wire ready, reverse, wxd,wvd,mul;
  wire [5:0] fn;
  wire [31:0] v_mask,x_result;
  wire [1023:0] v_result;
  InstrDecodeV2 decoder (
    .clock(clock),.reset(reset),.io_inst_0(inst),.io_inst_1(32'h13),
    .io_inst_mask_0(valid),.io_inst_mask_1(1'b0),.io_pc(tag<<2),.io_wid(tag[2:0]),
    .io_sm_id(8'h5a),.io_flush_wid_valid(1'b0),.io_flush_wid_bits(3'b0),
    .io_control_0_alu_fn(fn),.io_control_0_reverse(reverse),.io_control_0_mul(mul),
    .io_control_0_wxd(wxd),.io_control_0_wvd(wvd));
  vMULv2 dut (
    .clock(clock),.reset(reset),.io_in_valid(valid),.io_in_ready(ready),
    .io_in_bits_ctrl_wid(tag[2:0]),.io_in_bits_ctrl_reverse(reverse),
    .io_in_bits_ctrl_alu_fn(fn),.io_in_bits_ctrl_reg_idxw(8'h03),
    .io_in_bits_ctrl_wxd(wxd),.io_in_bits_ctrl_wvd(wvd),
    .io_in_bits_ctrl_spike_info_sm_id(8'h5a),.io_in_bits_ctrl_spike_info_pc(tag<<2),
    .io_in_bits_ctrl_spike_info_inst(inst),.io_in_bits_ctrl_spike_info_dispatch_id(tag),
    .io_in_bits_ctrl_spike_info_is_extended(1'b0),
    .io_out_x_ready(rx),.io_out_v_ready(rv),.io_out_x_bits_wb_wxd_rd(x_result),
    """+",\n    ".join(wires)+""");
  integer fd,rc;
  initial begin
    fd=$fopen("inputs.txt","r");
    while (!$feof(fd)) begin
      rc=$fscanf(fd,"%d %d %d %d %h %h %h %h %h\\n",reset,valid,rx,rv,tag,inst,mask,in1,in2);
      if (rc!=9) $fatal(1,"input");
      #1;
      $display("ROW """ + fmt + """",
        ready,fn,reverse,mul,wxd,wvd,
        dut.ArrayMultiplier.mulDataModule.io_a,dut.ArrayMultiplier.mulDataModule.io_b,
        dut.ArrayMultiplier.mulDataModule.io_regEnables_0,
        dut.ArrayMultiplier.REG,dut.ArrayMultiplier.r_spike_info_dispatch_id,
        dut.ArrayMultiplier.r_alu_fn,dut.ArrayMultiplier._mulDataModule_io_result,
        dut.ArrayMultiplier.io_out_valid,dut.ArrayMultiplier.io_out_bits_ctrl_spike_info_dispatch_id,
        dut.ArrayMultiplier.io_out_bits_result,dut.ArrayMultiplier.io_out_ready,
        dut.io_out_x_valid,dut.io_out_x_bits_spike_info_dispatch_id,x_result,
        {dut.io_out_x_bits_warp_id,dut.io_out_x_bits_reg_idxw,dut.io_out_x_bits_spike_info_sm_id,
         dut.io_out_x_bits_spike_info_pc,dut.io_out_x_bits_spike_info_inst,dut.io_out_x_bits_spike_info_is_extended},
        dut.io_out_v_valid,dut.io_out_v_bits_spike_info_dispatch_id,v_result,v_mask,
        {dut.io_out_v_bits_warp_id,dut.io_out_v_bits_reg_idxw,dut.io_out_v_bits_spike_info_sm_id,
         dut.io_out_v_bits_spike_info_pc,dut.io_out_v_bits_spike_info_inst,dut.io_out_v_bits_spike_info_is_extended});
      clock=1; #1; clock=0;
    end
    $finish;
  end
endmodule
"""


def build(src, folder, work):
    folder.mkdir(parents=True,exist_ok=False)
    rtl = folder/"rtl"
    rtl.mkdir()
    files = {}
    for name in MODULES:
        p=src/(name+".sv")
        files[p.name]=sha256(p.read_bytes()).hexdigest()
        shutil.copyfile(p,rtl/p.name)
    (folder/"Test.sv").write_text(testbench())
    cmd=["verilator","--binary","--timing","--top-module","Test","-j","8",
         "-Wno-PINMISSING","-Wno-fatal","-CFLAGS","-O1","--Mdir",str(work.resolve()),
         "Test.sv"]+["rtl/"+name for name in files]
    with (folder/"compile.log").open("w") as log:
        p=subprocess.run(cmd,cwd=folder,stdout=log,stderr=subprocess.STDOUT)
    cmd[cmd.index("--Mdir")+1] = "$WORK"
    (folder/"build.json").write_text(json.dumps(dict(cmd=cmd,exit=p.returncode,files=files,fields=FIELDS,
          version=subprocess.check_output(["verilator","--version"],text=True).strip()),indent=2)+"\n")
    p.check_returncode()


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    for item in ("rtl","folder","work"):
        ap.add_argument(item,type=Path)
    args=ap.parse_args()
    build(args.rtl,args.folder,args.work)
