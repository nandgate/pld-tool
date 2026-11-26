// cntr - a 4-bit up-counter with an asynchronous reset, on a GAL22V10.
//
// The reset uses the 22V10's global AR term; each bit's next state is a
// sum of products over the counter's own outputs, fed back through the array.
module cntr (
    input  wire clk,
    input  wire rst,
    output reg [3:0] q
);
    always @(posedge clk or posedge rst)
        if (rst) q <= 4'b0000;
        else     q <= q + 1'b1;
endmodule
