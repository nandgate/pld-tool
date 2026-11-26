// SPIchip - uSPI-CHIP: SPI master peripheral with a parallel host bus interface.
//
// Two asynchronous clock domains:
//   Bus domain   - host accesses; no CLK involvement. Writes latch on the
//                  trailing (rising) edge of WRn. Reads drive D[7:0]
//                  combinationally.
//   SPI domain   - driven by CLK. Clock divider, shift register, bit counter,
//                  and SPI state machine all live here.
//
// Bus -> SPI crossings use a toggle synchronizer (2-stage sync + edge detect).
// SPI -> Bus crossings (ACT flag, shift_reg readback) are async; the host
// disambiguates via the ACT bit (polled, self-correcting across metastability).

module spichip (
    input  wire       RSTn,
    output wire       ACTn,
    input  wire       CLK,
    inout  wire [7:0] D,
    input  wire       CEn,
    input  wire       CSn,
    input  wire       RDn,
    input  wire       WRn,
    input  wire       A0,
    output wire       SCK,
    output wire       MOSI,
    input  wire       MISO,
    output wire [3:0] O,
    input  wire       IN0,
    input  wire       DIV1,
    input  wire       DIV0,
    input  wire       H
);

    // ============================================================
    // Strap pin latches (DIV1, DIV0, H).
    // Captured on the rising edge of RSTn (reset deassertion) and held
    // thereafter. The straps MUST be statically tied high or low on the
    // board (no jumpers/DIP switches that can float or bounce).
    //
    // NOTE: these three FFs look redundant for hard-strapped pins -- the
    // values never change, so combinational reads would be functionally
    // identical. They are kept on purpose: dropping them and feeding the
    // pins straight into the divider mux costs 3 fewer FFs but pushes LAB
    // fan-in past the packing limit. Registering the straps gives the fitter
    // clean, low-fan-in feedback nodes. On this near-full part the binding
    // resource is LAB fan-in, not FF count, so this latch is load-bearing.
    // ============================================================
    reg [1:0] div_strap;
    reg       h_strap;

    always @(posedge RSTn) begin
        div_strap <= {DIV1, DIV0};
        h_strap   <= H;
    end

    // ============================================================
    // Host bus access decode (combinational).
    // ============================================================
    wire selected     = ~CEn & ~CSn;
    wire data_access  = selected & ~A0;   // data register (A0=0)
    wire stat_access  = selected &  A0;   // control(write)/status(read) register

    wire rd_data      = data_access & ~RDn;
    wire rd_stat      = stat_access & ~RDn;

    // ============================================================
    // Control register (FRE, SP0, O3..O0) - bus domain.
    // Latches on the rising edge of WRn when writing the status/control reg.
    // MWE (D[7]) gates writes to FRE/SP0; OWE (D[6]) gates writes to O3..O0.
    // ============================================================
    reg       fre;
    reg       sp0;
    reg [3:0] o_out;

    always @(posedge WRn or negedge RSTn) begin
        if (~RSTn) begin
            fre   <= 1'b0;
            sp0   <= 1'b0;
            o_out <= 4'b1111;
        end else if (stat_access) begin
            if (D[7]) begin            // MWE
                fre <= D[5];
                sp0 <= D[4];
            end
            if (D[6]) begin            // OWE
                o_out <= D[3:0];
            end
        end
    end

    // ============================================================
    // Data register write + start-from-write toggle - bus domain.
    // Trailing edge of WRn while accessing the data register:
    //   - capture D into tx_data_latch (this byte will be shifted out)
    //   - toggle wr_start_tgl so the CLK domain can detect a new event
    // ============================================================
    reg [7:0] tx_data_latch;
    reg       wr_start_tgl;

    always @(posedge WRn or negedge RSTn) begin
        if (~RSTn) begin
            tx_data_latch <= 8'h00;
            wr_start_tgl  <= 1'b0;
        end else if (data_access) begin
            tx_data_latch <= D;
            wr_start_tgl  <= ~wr_start_tgl;
        end
    end

    // ============================================================
    // Start-from-read toggle - bus domain.
    // Trailing edge of RDn while reading the data register, when FRE=1.
    // The transaction will be started with 0x00 on MOSI (per spec).
    // ============================================================
    reg rd_start_tgl;

    always @(posedge RDn or negedge RSTn) begin
        if (~RSTn) begin
            rd_start_tgl <= 1'b0;
        end else if (data_access & fre) begin
            rd_start_tgl <= ~rd_start_tgl;
        end
    end

    // ============================================================
    // CDC: bus-domain toggles -> CLK domain (2FF sync + edge detect).
    // sync[0]/sync[1] are the two synchronizer stages; sync[2] is the
    // previous-cycle copy for edge detection.
    // ============================================================
    reg [2:0] wr_sync;
    reg [2:0] rd_sync;

    always @(posedge CLK or negedge RSTn) begin
        if (~RSTn) begin
            wr_sync <= 3'b000;
            rd_sync <= 3'b000;
        end else begin
            wr_sync <= {wr_sync[1:0], wr_start_tgl};
            rd_sync <= {rd_sync[1:0], rd_start_tgl};
        end
    end

    wire wr_start_pulse = wr_sync[2] ^ wr_sync[1];
    wire rd_start_pulse = rd_sync[2] ^ rd_sync[1];

    // ============================================================
    // Clock divider configuration (combinational from latched straps + SP0).
    // half_period = number of CLK cycles per SCK half-period, minus 1.
    //
    //   SP0=0 (LOW mode):  DIV1 DIV0 = 00 -> /8   (half = 4)
    //                                  01 -> /16  (half = 8)
    //                                  10 -> /32  (half = 16)
    //                                  11 -> /64  (half = 32)
    //   SP0=1 (HIGH mode): H = 0          -> /2   (half = 1)
    //                      H = 1          -> /4   (half = 2)
    // ============================================================
    wire [4:0] half_period =
        sp0 ? (h_strap ? 5'd1 : 5'd0)
            : (div_strap == 2'b00 ? 5'd3
             : div_strap == 2'b01 ? 5'd7
             : div_strap == 2'b10 ? 5'd15
                                  : 5'd31);

    // ============================================================
    // SPI state machine - CLK domain.
    //   S_IDLE : SCK low, waiting for start_pulse.
    //   S_LOW  : SCK low for half_period+1 CLK cycles, then drive SCK high
    //            and sample MISO.
    //   S_HIGH : SCK high for half_period+1 CLK cycles, then drive SCK low
    //            and shift the latched MISO bit into the shift register.
    // ============================================================
    localparam [1:0] S_IDLE = 2'd0;
    localparam [1:0] S_LOW  = 2'd1;
    localparam [1:0] S_HIGH = 2'd2;

    reg [1:0] state;
    reg [7:0] shift_reg;
    reg       miso_sample;
    reg       sck_reg;
    reg       act;
    reg [3:0] bits_left;
    reg [4:0] div_cnt;

    always @(posedge CLK or negedge RSTn) begin
        if (~RSTn) begin
            state       <= S_IDLE;
            shift_reg   <= 8'h00;
            miso_sample <= 1'b0;
            sck_reg     <= 1'b0;
            act         <= 1'b0;
            bits_left   <= 4'd0;
            div_cnt     <= 5'd0;
        end else begin
            case (state)

                S_IDLE: begin
                    sck_reg <= 1'b0;
                    if (wr_start_pulse | rd_start_pulse) begin
                        // FRE-read sends 0x00; write sends the latched byte.
                        // (If both pulses arrived in the same CLK cycle, the
                        // host violated the "wait for ACT=0" rule; we serve
                        // the write.)
                        shift_reg <= wr_start_pulse ? tx_data_latch : 8'h00;
                        bits_left <= 4'd8;
                        div_cnt   <= half_period;
                        act       <= 1'b1;
                        state     <= S_LOW;
                    end
                end

                S_LOW: begin
                    if (div_cnt == 5'd0) begin
                        sck_reg     <= 1'b1;
                        miso_sample <= MISO;       // sample on rising edge
                        div_cnt     <= half_period;
                        state       <= S_HIGH;
                    end else begin
                        div_cnt <= div_cnt - 5'd1;
                    end
                end

                S_HIGH: begin
                    if (div_cnt == 5'd0) begin
                        sck_reg   <= 1'b0;
                        // Shift in the bit we sampled at the prior rising
                        // edge. MOSI updates implicitly because MOSI is
                        // driven combinationally from shift_reg[7].
                        shift_reg <= {shift_reg[6:0], miso_sample};
                        if (bits_left == 4'd1) begin
                            act       <= 1'b0;
                            bits_left <= 4'd0;
                            state     <= S_IDLE;
                        end else begin
                            bits_left <= bits_left - 4'd1;
                            div_cnt   <= half_period;
                            state     <= S_LOW;
                        end
                    end else begin
                        div_cnt <= div_cnt - 5'd1;
                    end
                end

                default: state <= S_IDLE;
            endcase
        end
    end

    // ============================================================
    // Outputs.
    // ============================================================
    assign SCK  = sck_reg;
    assign MOSI = shift_reg[7];
    assign ACTn = ~act;
    assign O    = o_out;

    // Host bus read (combinational, drives D when read strobe active).
    // Status register layout: {ACT, IN0, FRE, SP0, O3, O2, O1, O0}
    wire [7:0] status_byte = {act, IN0, fre, sp0, o_out};

    // OE hoisted explicit and A0-independent. A nested `?:` with the 'bz only in
    // the inner else makes Yosys tribuf infer OE from the inner branch alone
    // (= rd_stat, A0=1), so data reads (A0=0) never drove the bus. One clean
    // `d_oe ? d_out : 'bz` gives OE = rd_data | rd_stat = selected & ~RDn.
    wire       d_oe  = rd_data | rd_stat;
    wire [7:0] d_out = rd_data ? shift_reg : status_byte;

    assign D = d_oe ? d_out : 8'hzz;

endmodule
