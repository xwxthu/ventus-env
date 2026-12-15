"""One-step SAT proof with free current state and a symbolic 66-bit compressor-tree output."""
from pathlib import Path
import argparse
import hashlib
import json
import re
import subprocess


def trimmed(s):
    return re.sub(r"//[^\n]*","",s)


def isolate(text):
    src=trimmed(text[text.index("module ArrayMultiplier("):])
    # No ENABLE_INITIAL_REG_ macro in this formal run. Yosys accepts a local reg.
    # The variable is unconditionally assigned before being read in this process.
    a=src.index("`ifdef ENABLE_INITIAL_REG_")
    b=src.index("ArrayMulDataModule_6 mulDataModule (",a)
    assert src[a:b].strip().endswith("`endif") and src.count("automatic logic _GEN_1;")==1
    src=(src[:a]+src[b:]).replace("automatic logic _GEN_1;","reg _GEN_1;")
    start=src.index("ArrayMulDataModule_6 mulDataModule (")
    end=src.index(");",start)+2
    match=re.fullmatch(r"ArrayMulDataModule_6 mulDataModule \(\s*\.clock\s*\(clock\),\s*"
                       r"\.io_a\s*\((.*?)\),\s*\.io_b\s*\((.*?)\),\s*"
                       r"\.io_regEnables_0\s*\((.*?)\),\s*\.io_result\s*\(_mulDataModule_io_result\)\s*\);",
                       src[start:end],flags=re.S)
    assert match
    ea,eb,en=match.groups()
    body=f"""
    wire [32:0] measured_a = {ea};
    wire [32:0] measured_b = {eb};
    wire measured_enable = {en};
    assign _mulDataModule_io_result = free_product;
"""
    src=src[:start]+body+src[end:]
    src=src.replace("module ArrayMultiplier(","""module ArrayMultiplier(
  input [65:0] free_product,
  output [5:0] current_fn,
  output advancing,
  output bad_sign, bad_control, bad_meta, bad_value, bad_low,
  output reg [31:0] expected_result,
  output reg [65:0] previous_product,
""")
    assert src.rstrip().endswith("endmodule")
    return src[:src.rindex("endmodule")]


def metadata(stage):
    controls=("wid","reg_idxw","wvd","wxd","spike_info_sm_id","spike_info_pc","spike_info_inst",
              "spike_info_dispatch_id","spike_info_is_extended")
    first=("io_in_bits_ctrl_", "r_", "io_out_bits_ctrl_")[stage]
    second=("io_in_bits_mask_", "r_1_", "io_out_bits_mask_")[stage]
    return "{"+",".join([first+c for c in controls]+[second+str(i) for i in range(32)])+"}"


def miter(source):
    head=isolate(source)
    return head + """
  // A transfer can leave the first slot if the second slot is empty or can retire.
  wire can_send = !REG_1 || io_out_ready;
  wire can_take = !REG || can_send;
  wire take     = io_in_valid && can_take;
  assign current_fn = r_alu_fn;
  assign advancing  = REG && can_send;
  wire [5:0] op = io_in_bits_ctrl_alu_fn;
  wire [32:0] spec_a = {(op==21 || op==23) ? io_in_bits_a[31] : 1'b0, io_in_bits_a};
  wire [32:0] spec_b = {op==21 ? io_in_bits_b[31] : 1'b0, io_in_bits_b};
  assign bad_sign = (op>=20 && op<=23) && (measured_a!=spec_a || measured_b!=spec_b);
  wire [149:0] request = """ + metadata(0)+""";
  wire [149:0] first = """ + metadata(1)+""";
  wire [149:0] last = """ + metadata(2)+""";
  reg v0_next,v1_next,check_value,check_low;
  reg [149:0] first_next,last_next;
  reg [5:0] op_next;
  always @(posedge clock) begin
    v0_next <= !reset && (take || (!can_take && REG));
    v1_next <= !reset && (advancing || (!can_send && REG_1));
    first_next <= take ? request : first;
    last_next  <= advancing ? first : last;
    op_next <= take ? op : r_alu_fn;
    previous_product <= free_product;
    // A stalled or empty first slot must leave the output register unchanged.
    check_value <= !advancing || (current_fn>=20 && current_fn<=23);
    expected_result <= advancing ? (current_fn==20 ? free_product[31:0] : free_product[63:32])
                                 : io_out_bits_result_r;
    check_low <= advancing && current_fn==23;
  end
  assign bad_control = (io_in_ready!=can_take || io_out_valid!=REG_1 || measured_enable!=take
                        || REG!=v0_next || REG_1!=v1_next);
  assign bad_meta = first_next!=first || last_next!=last || op_next!=r_alu_fn;
  assign bad_value = check_value && (io_out_bits_result!=expected_result);
  assign bad_low = check_low && (io_out_bits_result!=previous_product[31:0]);
endmodule
"""


def prove(folder):
    src=(folder/"rtl"/"ArrayMultiplier.sv").read_text()
    out=folder/"formal"
    out.mkdir()
    (out/"miter.sv").write_text(miter(src))
    common=("read_verilog -sv miter.sv; hierarchy -top ArrayMultiplier; proc; opt; check -assert; "
            "sat -seq 2 -prove-skip 1 -show current_fn,advancing,free_product,io_out_bits_result,expected_result ")
    tests={"extension":"-prove bad_sign 0", "control":"-prove bad_control 0", "metadata":"-prove bad_meta 0",
           "low_on_hsu":"-prove bad_low 0", "all_selected":"-prove bad_value 0"}
    for i in range(20,24):
        tests[f"fn_{i:02x}"]=f"-set-at 1 current_fn {i} -prove bad_value 0"
    tests["negative_six"]=("-set-at 1 current_fn 23 -set-at 1 advancing 1 "
                           "-set-at 1 free_product 66'h3fffffffffffffffa -prove bad_value 0")
    results={}
    for key, goal in tests.items():
        path=out/(key+".ys")
        path.write_text(common+goal+"\n")
        with (out/(key+".log")).open("w") as f:
            subprocess.run(["yosys","-Q","-s",path.name],cwd=out,stdout=f,stderr=subprocess.STDOUT,check=True)
        log=(out/(key+".log")).read_text()
        success="no model found: SUCCESS!" in log
        assert success != ("model found: FAIL!" in log)
        results[key]=success
        print(key,success,flush=True)
    (out/"verdict.json").write_text(json.dumps(dict(source=hashlib.sha256(src.encode()).hexdigest(),
        yosys=subprocess.check_output(["yosys","-V"],text=True).strip(),proved=results),indent=2)+"\n")


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder",type=Path)
    prove(ap.parse_args().folder)
