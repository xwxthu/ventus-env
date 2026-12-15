`timescale 1ns/1ps
module tb;
  reg clk=0,rst=1,valid=0,sgn=0,accept=0;
  reg [31:0] a=0,d=0;
  wire ready,done;
  wire [31:0] q,r;
  IntDivMod dut(clk,rst,ready,valid,a,d,sgn,accept,done,q,r);
  integer fd,trace,output_fd,cycle=0,index=0,hold,n,t0,blocked=0;
  reg [31:0] first_q,first_r;
  task tick;
  begin
    #1;
    if(index<20)
      $fdisplay(trace,"%0d %0d %0b %0b %0b %0b %0b %0d %0d %0b %0b %08h %08h %08h %08h",
                index,cycle,rst,valid,ready,done,accept,dut.state,dut.cnt,dut.zeroQReg,dut.overflowReg,a,d,q,r);
    clk=1; #1; clk=0;
    cycle=cycle+1;
  end
  endtask
  initial begin
    fd=$fopen("stimuli.txt","r");
    trace=$fopen("cycles.txt","w");
    output_fd=$fopen("result.txt","w");
    if(!fd || !trace || !output_fd) $fatal(1,"files");
    tick; tick;
    rst=0;
    while (!$feof(fd)) begin
      n=$fscanf(fd,"%h %h %d %d\n",a,d,sgn,hold);
      if(n!=4) $fatal(1,"stimulus");
      valid=1; accept=(hold==0); #1;
      if(ready!==1'b1 || done!==1'b0) $fatal(1,"not ready");
      t0=cycle;
      tick;
      valid=0;
      while(done!==1'b1) begin
        if (cycle-t0>40) $fatal(1,"response timeout");
        tick;
      end
      first_q=q;first_r=r;
      $fdisplay(output_fd,"%0d %0d %08h %08h",index,cycle-t0,q,r);
      while(hold>0) begin
        if(done!==1'b1 || ready!==1'b0 || q!==first_q || r!==first_r) $fatal(1,"unstable");
        tick;
        blocked=blocked+1;
        hold=hold-1;
      end
      accept=1; #1;
      if(done!==1'b1 || q!==first_q || r!==first_r) $fatal(1,"changed on release");
      tick;
      index=index+1;
    end
    $display("responses %0d cycles %0d backpressure %0d",index,cycle,blocked);
    $finish;
  end
endmodule
