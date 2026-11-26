// regio — GAL22V10 registered output driven through a per-pin tri-state OE
// (mirrors oracle/regio.pld). The flop (qr<=a0) reaches the pad via its own
// output-enable term (q = oe ? qr : z), proving registered + OE coexist.
module regio (input wire clk, oe, a0, output wire q);
    reg qr;
    always @(posedge clk) qr <= a0;
    assign q = oe ? qr : 1'bz;
endmodule
