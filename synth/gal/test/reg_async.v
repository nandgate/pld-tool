// toolcov: async reset. front.py ACCEPTS the shape (device-neutral); the
// GAL16V8/20V8 have no global AR term so assemble.py rejects it there, while the
// GAL22V10 maps it onto its AR product term (see test/arst.v).
module reg_async (input wire clk, rst, d, output reg q);
    always @(posedge clk or posedge rst)
        if (rst) q <= 1'b0;
        else     q <= d;
endmodule
