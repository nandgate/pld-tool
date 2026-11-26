// sharecnt - four buried counters sharing ONE strap decode.
//
// The same counter, 3-state FSM with an unreachable encoding, reload at zero
// and strap-selected period as `burcnt`, four times over, with the control
// SHARED:
//
//   * `START` and `RSTn` reach all four units.
//   * the two strap pins `SEL0`/`SEL1` are decoded ONCE, four ways, and that
//     decode feeds all four units' period muxes - 4 units x 5 bits = 20 cones
//     over the same handful of product terms.
//
// That sharing is the point. A flatten-everything packer duplicates the decode
// into all 20 cones; a shared foldback column carries it once. The design sits
// at ~36 of 64 macrocells (~56% occupancy), where a failure still names its own
// cause.
//
// The counters are BURIED - no cnt bit and no state bit reaches a pin, so all 28
// of them land in buried macrocells (the part offers 40). Only the derived
// observables are pinned: per unit TICK (registered, fires on reload) and ZERO
// (combinational, reads the buried bits).
//
// SELF-DIAGNOSING: the four units are given DIFFERENT periods, and the four are
// distinct at every one of the four strap settings:
//
//     {SEL1,SEL0}    unit0  unit1  unit2  unit3
//         00           9     11      7      5
//         01          21     19     23     31
//         10          13     15     17     19
//         11          27     25     29     23
//
// so no permutation of the eight output pins reproduces the observed table - a
// mis-mapped pin cannot pass by luck. All twenty are odd and the larger ones
// need bit 4, so no counter bit is dead weight yosys could optimise away, and a
// dead low bit shifts a reload cadence that TICK and ZERO both show.
//
// Placement lives in sharecnt.pins.

// One unit: burcnt's counter, with the 2-way strap widened to the 4-way decode
// shared across all four instances.

module sharecnt_unit #(
    parameter [4:0] P00 = 5'd9,
    parameter [4:0] P01 = 5'd21,
    parameter [4:0] P10 = 5'd13,
    parameter [4:0] P11 = 5'd27
) (
    input  wire CLK,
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
    // 2'd3 unreachable - state[0] & state[1] is a don't-care for every
    // reachable state. Kept deliberately: the packer must handle an
    // unreachable cube.

    wire [4:0] period = SEL1 ? (SEL0 ? P11 : P10)
                             : (SEL0 ? P01 : P00);

    reg [1:0] state;
    reg [4:0] cnt;      // BURIED - never reaches a pin
    reg       tick;

    always @(posedge CLK or negedge RSTn) begin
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


module sharecnt (
    input  wire CLK,
    input  wire RSTn,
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

    sharecnt_unit #(.P00(5'd9),  .P01(5'd21), .P10(5'd13), .P11(5'd27)) u0 (
        .CLK(CLK), .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .TICK(T0), .ZERO(Z0));

    sharecnt_unit #(.P00(5'd11), .P01(5'd19), .P10(5'd15), .P11(5'd25)) u1 (
        .CLK(CLK), .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .TICK(T1), .ZERO(Z1));

    sharecnt_unit #(.P00(5'd7),  .P01(5'd23), .P10(5'd17), .P11(5'd29)) u2 (
        .CLK(CLK), .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .TICK(T2), .ZERO(Z2));

    sharecnt_unit #(.P00(5'd5),  .P01(5'd31), .P10(5'd19), .P11(5'd23)) u3 (
        .CLK(CLK), .RSTn(RSTn), .START(START), .SEL0(SEL0), .SEL1(SEL1),
        .TICK(T3), .ZERO(Z3));

endmodule
