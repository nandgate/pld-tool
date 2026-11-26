// 4-bit counter with synchronous reset, enable, and parallel load,
// plus a combinational decoder that drives prime_n low when q is prime.
//
// Ports:
//   clk     : rising-edge clock
//   rst     : synchronous reset (highest priority; forces q to 0)
//   load    : synchronous load (takes d into q on clock edge)
//   en      : count enable (lowest priority; q <= q + 1)
//   d       : 4-bit data input used when load=1
//   q       : 4-bit current count
//   prime_n : active-low; asserts 0 whenever q is prime (2, 3, 5, 7, 11, 13)
//
// Priority on the clock edge:
//   rst > load > en > hold
//
// The prime_n decoder is purely combinational on q, so it shows up as a
// separate timing path (Q -> PIA -> PT -> output pin), distinct from the
// register-to-register feedback path used by the counter itself.
module counter (
    input  wire       clk,
    input  wire       rst,
    input  wire       load,
    input  wire       en,
    input  wire [3:0] d,
    output reg  [3:0] q,
    output wire       prime_n
);

    always @(posedge clk) begin
        if (rst)
            q <= 4'b0000;
        else if (load)
            q <= d;
        else if (en)
            q <= q + 4'b0001;
    end

    // Primes in 0..15 are 2, 3, 5, 7, 11, 13 -- six minterms.
    // Active-low so a single LED to VCC lights on prime values, the usual CPLD idiom.
    assign prime_n = ~((q == 4'd2)  | (q == 4'd3)  |
                       (q == 4'd5)  | (q == 4'd7)  |
                       (q == 4'd11) | (q == 4'd13));

endmodule
