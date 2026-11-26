// 4-bit ALU (purely combinational - no clock, no flip-flops).
//
// Inputs:
//   a, b : 4-bit operands
//   op   : 3-bit operation selector
//
// Outputs:
//   y    : 4-bit result
//   cout : carry-out (meaningful for ADD/SUB; 0 for logical ops)
//   zero : 1 when y == 0
//
// Opcodes:
//   3'b000  ADD   y = a + b           cout = carry
//   3'b001  SUB   y = a - b           cout = borrow (1 when a < b)
//   3'b010  AND   y = a & b
//   3'b011  OR    y = a | b
//   3'b100  XOR   y = a ^ b
//   3'b101  NOT   y = ~a              (b ignored)
//   3'b110  SHL   y = a << 1          cout = bit shifted out (a[3])
//   3'b111  SHR   y = a >> 1          cout = bit shifted out (a[0])

module alu (
    input  wire [3:0] a,
    input  wire [3:0] b,
    input  wire [2:0] op,
    output reg  [3:0] y,
    output reg        cout,
    output wire       zero
);

    // 5-bit temporaries so we can capture the carry bit on add/sub.
    reg [4:0] add_result;
    reg [4:0] sub_result;

    always @* begin
        // Defaults so we never infer a latch.
        y    = 4'b0000;
        cout = 1'b0;

        add_result = {1'b0, a} + {1'b0, b};
        sub_result = {1'b0, a} - {1'b0, b};

        case (op)
            3'b000: begin                          // ADD
                y    = add_result[3:0];
                cout = add_result[4];
            end
            3'b001: begin                          // SUB
                y    = sub_result[3:0];
                cout = sub_result[4];              // borrow flag
            end
            3'b010: y = a & b;                     // AND
            3'b011: y = a | b;                     // OR
            3'b100: y = a ^ b;                     // XOR
            3'b101: y = ~a;                        // NOT (b ignored)
            3'b110: begin                          // SHL
                y    = {a[2:0], 1'b0};
                cout = a[3];
            end
            3'b111: begin                          // SHR
                y    = {1'b0, a[3:1]};
                cout = a[0];
            end
        endcase
    end

    assign zero = (y == 4'b0000);

endmodule
