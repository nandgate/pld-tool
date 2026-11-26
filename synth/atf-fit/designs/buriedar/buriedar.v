// buriedar - a buried register with an async reset, read by one output (10c).
// q has no pin (buried); it also carries an async clear (-> global GCLR), and a
// single consumer y=q&b. Exercises buried-node placement together with the
// async-reset recipe (gclr_mux + GCLR.invert) on a pinless macrocell.
module buriedar(input clk, input rstn, input a, input b, output y);
    reg q;
    always @(posedge clk or negedge rstn)
        if (!rstn) q <= 1'b0;
        else       q <= a;
    assign y = q & b;
endmodule
