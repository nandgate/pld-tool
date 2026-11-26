// pubhost - a foldback PUBLISHER riding on a TRI-STATE or PT-CLOCKED host.
//
// Two per-macrocell CO-LOCATIONS:
//
//     FLBpub + tristate    a cell publishes a foldback on PT1 and spends PT5
//                          on an output enable
//     FLBpub + ptclk       a cell publishes a foldback on PT1 and spends PT4
//                          on a product-term clock
//
// The packer chooses its publisher hosts and cannot be told; the only lever is
// to make many publishers exist and make the row-spending cells the attractive
// hosts. So:
//
//   * `sharecnt`'s shape - FOUR units sharing ONE strap decode - because a
//     shared decode read by many cones is what makes `_extract_dual_foldbacks`
//     fire; a merely wide OR is buried as a node instead.
//
//   * Units 2 and 3 are clocked by GATE, an ORDINARY I/O pin, so every one of
//     their ~16 registers takes a PRODUCT-TERM clock on PT4. That is a large
//     population of ptclk cells for a publisher to land on.
//
//   * All four TICK outputs are TRI-STATE, so their macrocells spend PT5 on the
//     output enable. Their data cone is a single term (`tick`), leaving PT1
//     free - which makes them the CHEAPEST available publisher hosts.
//
// THE PACKER STILL CHOOSES. This design raises the odds; it does not command.
// Which co-locations a fit actually has is read from its fuse map.
//
//   CLK  = TQFP 40  GCLK2, clocks units 0 and 1
//   GATE = TQFP 44  ordinary I/O pin => PT4 clock for units 2 and 3
//   RSTn = TQFP 39  global CLR
//   EN   = TQFP 14  tri-state output enable for T0..T3

module pubhost_unit #(
    parameter [4:0] P00 = 5'd9,
    parameter [4:0] P01 = 5'd21,
    parameter [4:0] P10 = 5'd13,
    parameter [4:0] P11 = 5'd27
) (
    input  wire CK,
    input  wire RSTn,
    input  wire START,
    input  wire SEL0,
    input  wire SEL1,
    output wire TICK,
    output wire ZERO
);

    localparam [1:0] S_IDLE = 2'd0;
    localparam [1:0] S_LOW  = 2'd1;
    localparam [1:0] S_HIGH = 2'd2;
    // 2'd3 unreachable - kept deliberately: the packer must handle an
    // unreachable cube.

    wire [4:0] period = SEL1 ? (SEL0 ? P11 : P10)
                             : (SEL0 ? P01 : P00);

    reg [1:0] state;
    reg [4:0] cnt;      // BURIED - never reaches a pin
    reg       tick;

    always @(posedge CK or negedge RSTn) begin
        if (!RSTn) begin
            state <= S_IDLE;
            cnt   <= 5'd0;
            tick  <= 1'b0;
        end else begin
            tick <= 1'b0;
            case (state)
                S_IDLE: begin
                    if (START) begin
                        cnt   <= period;
                        state <= S_LOW;
                    end
                end
                S_LOW: begin
                    if (cnt == 5'd0) begin
                        cnt   <= period;
                        tick  <= 1'b1;
                        state <= S_HIGH;
                    end else begin
                        cnt <= cnt - 5'd1;
                    end
                end
                S_HIGH: begin
                    if (cnt == 5'd0) begin
                        cnt   <= period;
                        tick  <= 1'b1;
                        state <= S_LOW;
                    end else begin
                        cnt <= cnt - 5'd1;
                    end
                end
                default: state <= S_IDLE;
            endcase
        end
    end

    assign TICK = tick;
    assign ZERO = (cnt == 5'd0);   // combinational cone reading the buried bits

endmodule


module pubhost (
    input  wire CLK,
    input  wire RSTn,
    input  wire GATE,
    input  wire EN,
    input  wire START,
    input  wire SEL0,
    input  wire SEL1,
    output wire T0,
    output wire T1,
    output wire T2,
    output wire T3,
    output wire Z0,
    output wire Z1,
    output wire Z2,
    output wire Z3
);

    wire t0, t1, t2, t3;

    // Units 0 and 1 on the GLOBAL clock (GCLK2).
    pubhost_unit #(.P00(5'd9),  .P01(5'd21), .P10(5'd13), .P11(5'd27)) u0 (
        .CK(CLK),  .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .TICK(t0), .ZERO(Z0));

    pubhost_unit #(.P00(5'd11), .P01(5'd19), .P10(5'd15), .P11(5'd25)) u1 (
        .CK(CLK),  .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .TICK(t1), .ZERO(Z1));

    // Units 2 and 3 on the PRODUCT-TERM clock: GATE is an ordinary I/O pin, so
    // every register in these two units clocks off PT4.
    pubhost_unit #(.P00(5'd7),  .P01(5'd23), .P10(5'd17), .P11(5'd29)) u2 (
        .CK(GATE), .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .TICK(t2), .ZERO(Z2));

    pubhost_unit #(.P00(5'd5),  .P01(5'd31), .P10(5'd19), .P11(5'd23)) u3 (
        .CK(GATE), .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .TICK(t3), .ZERO(Z3));

    // Tri-state TICKs: PT5 holds the output enable, the data cone is one term,
    // so PT1 is free and these are the cheapest publisher hosts in the design.
    // The enabled value is 0 most of the time, which is what makes a high-Z
    // observation conclusive under a one-sided pull-up.
    assign T0 = EN ? t0 : 1'bz;
    assign T1 = EN ? t1 : 1'bz;
    assign T2 = EN ? t2 : 1'bz;
    assign T3 = EN ? t3 : 1'bz;

endmodule
