// asettri - a TRI-STATE async-set output: the one real PT5 conflict.
// PT5 is a single product term and both the output-enable and the async-set
// term want it, so the packer must bury the register and make the pad a
// pass-through reader. (An ALWAYS-DRIVEN async-set output is not a conflict --
// see designs/asetpin -- because oe_mux=VCC_pt5 reads as plain VCC once
// pt5_func=as.)
module asettri(input clk, input rstn, input a, input en, output o);
    reg s;
    always @(posedge clk or negedge rstn)
        if (!rstn) s <= 1'b1;
        else       s <= a;
    assign o = en ? s : 1'bz;
endmodule
