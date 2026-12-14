// Apply a trace of nested reconvergence events to the generated, unmodified DUT.
// The shadow model is driven by the intended operations, never by DUT outputs.
module tb;
  reg clock=0, reset=0, push=0, pop=0;
  reg [31:0] rpc, alt, saved, parent, pc;
  wire jump, empty;
  wire [31:0] nextpc, mask;
  integer file, trace, index, rc, op, fault, sp=0;
  reg [31:0] obj_pc[0:63], obj_mask[0:63], match_pc[0:63];
  reg take;
  integer errors;
  branch_join_stack dut(clock,reset,push,pop,rpc,
      alt ^ (fault==1 ? 32'd4 : 0), saved ^ (fault==2 ? 32'd1 : 0),
      parent ^ (fault==3 ? 32'd1 : 0), pc, jump,nextpc,mask,empty);
  initial begin
    file=$fopen("stimuli.hex","r");
    while (!$feof(file)) begin
      rc=$fscanf(file,"%d %d %d %h %h %h %h %h %d",trace,index,op,rpc,alt,saved,parent,pc,fault);
      if(rc==9) begin
        reset=op==0; push=op==1; pop=op==2;
        #1;
        take=pop && sp>0 && pc==match_pc[sp-1];
        errors=0;
        if (!reset) begin
          if(empty!==(sp==0)) errors=errors|1;
          if(jump!==take) errors=errors|2;
          if(take && nextpc!==obj_pc[sp-1]) errors=errors|4;
          if(take && mask!==obj_mask[sp-1]) errors=errors|8;
          if(push && sp+2>32) errors=errors|16;
          if(dut.wr_ptr!==sp[5:0]) errors=errors|32;
          if(sp>0 && dut.rd_ptr!==sp-1) errors=errors|64;
          $display("row %0d %0d %0d %0d %0d %0d %0d %h %h %0d",trace,index,sp,dut.wr_ptr,dut.rd_ptr,empty,jump,nextpc,mask,errors);
        end
        if(reset) sp=0;
        else if(push) begin
          obj_pc[sp]=rpc; obj_mask[sp]=parent; match_pc[sp]=rpc;
          obj_pc[sp+1]=alt; obj_mask[sp+1]=saved; match_pc[sp+1]=rpc;
          sp=sp+2;
        end
        else if(take) sp=sp-1;
        #1; clock=1; #1; clock=0; #1;
      end
      else if(rc!=-1 && rc!=0) $fatal(1,"incomplete input");
    end
    $finish;
  end
endmodule
