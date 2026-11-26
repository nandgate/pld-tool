// ptshare - PT-ROW CO-TENANCY on one macrocell.
//
// Several functions share the five product-term rows of a SINGLE macrocell: a
// foldback publisher (PT1) riding on a host that already spends other rows on an
// output enable (PT5), a product-term clock (PT4), or an async set (PT5); and a
// product-term clock on a BURIED cell rather than a pinned one. Publishing
// spends PT1, the FIRST row, so the host's own cover has to start at PT2.
//
// WHY THE DESIGN IS AN FSM. A wide shared OR read by several consumers is
// buried as a combinational node and read through MC_FB, and no foldback is
// published at all. What makes the packer publish (`_extract_dual_foldbacks`)
// is an FSM whose STATE DECODE cubes are read by many next-state cones at once,
// as in divcnt. So this is divcnt's core with the consumers moved onto
// row-spending hosts:
//
//   TICK, ACT   TRI-STATE outputs        -> OE on PT5
//   ASET        async-SET register       -> set term on PT5
//   AUX         PT-clocked register      -> clock on PT4
//   (internal)  PT-clocked, no pad       -> buried + ptclk
//
// THE PACKER CHOOSES ITS PUBLISHERS - THIS DESIGN CANNOT DICTATE THEM. Which
// co-locations a fit actually has is read from its fuse map, not assumed from
// this list.

module ptshare (
    input  wire CLK,
    input  wire RSTn,
    input  wire GATE,
    input  wire EN,
    input  wire START,
    input  wire SEL,
    output wire S0,
    output wire C0,
    output wire C1,
    output wire C2,
    output wire TICK,
    output wire ACT,
    output wire AUX,
    output wire ASET
);

    localparam [1:0] S_IDLE = 2'd0;
    localparam [1:0] S_LOW  = 2'd1;
    localparam [1:0] S_HIGH = 2'd2;

    wire [2:0] period = SEL ? 3'd5 : 3'd2;

    reg [1:0] state;
    reg [2:0] cnt;
    reg       tick;
    reg       act;
    reg       aux;      // PT-clocked, pinned
    reg       bur;      // PT-clocked, buried (two readers below)
    reg       aseten;   // async-SET

    // ---- the FSM core: its state decode is what gets published -------------
    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) begin
            state <= S_IDLE;
            cnt   <= 3'd0;
            tick  <= 1'b0;
            act   <= 1'b0;
        end else begin
            tick <= 1'b0;
            case (state)
                S_IDLE: begin
                    if (START) begin
                        cnt   <= period;
                        act   <= 1'b1;
                        state <= S_LOW;
                    end
                end
                S_LOW: begin
                    if (cnt == 3'd0) begin
                        cnt   <= period;
                        tick  <= 1'b1;
                        state <= S_HIGH;
                    end else begin
                        cnt <= cnt - 3'd1;
                    end
                end
                S_HIGH: begin
                    if (cnt == 3'd0) begin
                        cnt   <= period;
                        act   <= 1'b0;
                        state <= S_IDLE;
                    end else begin
                        cnt <= cnt - 3'd1;
                    end
                end
                default: state <= S_IDLE;
            endcase
        end
    end

    // ---- async-SET register reading the FSM decode (set term on PT5) -------
    always @(posedge CLK or negedge RSTn) begin
        if (!RSTn) aseten <= 1'b1;
        else       aseten <= (state == S_HIGH) & (cnt == 3'd0);
    end

    // ---- PT-clocked register, PINNED (clock on PT4) ------------------------
    always @(posedge GATE or negedge RSTn) begin
        if (!RSTn) aux <= 1'b0;
        else       aux <= (state == S_LOW) ^ cnt[0];
    end

    // ---- PT-clocked register, BURIED: two readers force it off a pad -------
    always @(posedge GATE or negedge RSTn) begin
        if (!RSTn) bur <= 1'b0;
        else       bur <= (state == S_HIGH) ^ cnt[1];
    end

    assign S0 = state[0];
    assign C0 = cnt[0];
    assign C1 = cnt[1];
    assign C2 = cnt[2];

    // Tri-state outputs: OE on PT5, data from the FSM.
    // The enabled value is chosen so the LOW level is the informative one:
    // with a one-sided pull-up only `0 while enabled -> 1 while disabled` is
    // conclusive for high-Z.
    // TICK also reads `bur`, which is what gives `bur` its SECOND consumer -
    // one reader is not enough to force burial, the packer would just pin it.
    assign TICK = EN ? (tick ^ bur) : 1'bz;
    assign ACT  = EN ? act          : 1'bz;

    assign AUX  = aux;
    // XOR, not AND. With `ASET = aseten & bur` the async-set value is MASKED
    // whenever bur is 0 - which it is on every reset - so a change to aseten's
    // set value would change nothing in the golden data, and the PT5 async set
    // would go untested. XOR lets aseten through regardless of bur while still
    // keeping bur's second consumer.
    assign ASET = aseten ^ bur;      // the other reader of `bur`

endmodule
