// dffr - D flip-flop with a global clock and an async (active-low) reset.
// The reset routes to the device-global clear (GCLR) net, sourced from the
// dedicated clear pin (39).

module dffr(input clk, input rstn, input d, output q);
    reg qr;
    always @(posedge clk or negedge rstn)
        if (!rstn) qr <= 1'b0;
        else       qr <= d;
    assign q = qr;
endmodule
