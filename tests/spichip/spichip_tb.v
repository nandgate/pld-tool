// Testbench for SPIchip (uSPI-CHIP).
//
// Drives the host bus async to CLK (the chip's bus domain has no CLK
// involvement) and includes a small behavioral SPI slave so the master has
// something to talk to over MISO/MOSI.
//
// Covers:
//   - reset state (status reg, ACTn, O3..O0)
//   - control reg writes with MWE / OWE gating
//   - data reg write triggers an SPI transaction; both ends verify
//   - FRE=1 read triggers a transaction that sends 0x00
//   - strap-driven LOW divider (DIV1,DIV0 = 00 -> /8)
//
`timescale 1ns / 1ps

module spichip_tb;

    // ----- DUT plumbing ------------------------------------------------------
    // Start RSTn high so we can pulse it low - the design's async reset
    // triggers on the falling edge of RSTn; strap latches fire on the rising
    // edge when reset is released.
    reg        RSTn = 1'b1;
    reg        CLK  = 1'b0;
    reg        CEn  = 1'b1;
    reg        CSn  = 1'b1;
    reg        RDn  = 1'b1;
    reg        WRn  = 1'b1;
    reg        A0   = 1'b0;

    // Bidirectional data bus: testbench drives D when D_oe is high.
    wire [7:0] D;
    reg  [7:0] D_drv = 8'hzz;
    reg        D_oe  = 1'b0;
    assign D = D_oe ? D_drv : 8'hzz;

    wire       ACTn;
    wire       SCK;
    wire       MOSI;
    wire       MISO;
    wire [3:0] O;
    reg        IN0  = 1'b0;

    // Strap pins: /8 LOW divider, /4 HIGH (HIGH unused in this TB).
    reg        DIV1 = 1'b0;
    reg        DIV0 = 1'b0;
    reg        H    = 1'b1;

    spichip dut (
        .RSTn (RSTn),
        .ACTn (ACTn),
        .CLK  (CLK),
        .D    (D),
        .CEn  (CEn),
        .CSn  (CSn),
        .RDn  (RDn),
        .WRn  (WRn),
        .A0   (A0),
        .SCK  (SCK),
        .MOSI (MOSI),
        .MISO (MISO),
        .O    (O),
        .IN0  (IN0),
        .DIV1 (DIV1),
        .DIV0 (DIV0),
        .H    (H)
    );

    // 100 MHz CLK -> /8 SCK = 12.5 MHz, 8-bit transaction ~640 ns.
    always #5 CLK = ~CLK;

    // ----- Behavioral SPI slave ---------------------------------------------
    // Drives MISO with slave_tx (MSB first). Captures MOSI into slave_rx.
    // Re-arms on the falling edge of ACTn (transaction start).
    reg [7:0] slave_tx    = 8'h00;
    reg [7:0] slave_tx_sh = 8'h00;
    reg [7:0] slave_rx    = 8'h00;
    reg [2:0] slave_bit   = 3'd7;

    assign MISO = slave_tx_sh[7];

    always @(negedge ACTn) begin
        slave_tx_sh = slave_tx;
        slave_rx    = 8'h00;
        slave_bit   = 3'd7;
    end

    always @(posedge SCK) begin
        slave_rx[slave_bit] = MOSI;
    end
    always @(negedge SCK) begin
        slave_tx_sh = {slave_tx_sh[6:0], 1'b0};
        if (slave_bit != 0) slave_bit = slave_bit - 1;
    end

    // ----- Bus access tasks --------------------------------------------------
    // Async to CLK; emulates a host CPU driving CEn/CSn/RDn/WRn/A0/D.
    task bus_write(input addr, input [7:0] data);
        begin
            A0    = addr;
            D_drv = data;
            D_oe  = 1'b1;
            #2;
            CEn = 1'b0; CSn = 1'b0;
            #2;
            WRn = 1'b0;
            #20;                    // hold WRn low
            WRn = 1'b1;             // trailing edge - chip latches here
            #4;
            CEn = 1'b1; CSn = 1'b1;
            D_oe  = 1'b0;
            D_drv = 8'hzz;
            #4;
        end
    endtask

    task bus_read(input addr, output [7:0] data);
        begin
            A0   = addr;
            D_oe = 1'b0;
            #2;
            CEn = 1'b0; CSn = 1'b0;
            #2;
            RDn = 1'b0;
            #20;                    // wait for D to settle
            data = D;
            RDn = 1'b1;             // trailing edge - FRE may fire here
            #4;
            CEn = 1'b1; CSn = 1'b1;
            #4;
        end
    endtask

    // Wait for any in-flight SPI transaction to finish (ACTn high again).
    task wait_idle;
        begin
            #200;                   // give CDC + start-up some margin
            @(posedge ACTn);
            #20;
        end
    endtask

    // ----- Scoreboard --------------------------------------------------------
    integer pass_count = 0;
    integer fail_count = 0;

    task check8(input [255:0] name, input [7:0] got, input [7:0] expected);
        begin
            if (got === expected) begin
                $display("PASS %-22s : %02h", name, got);
                pass_count = pass_count + 1;
            end else begin
                $display("FAIL %-22s : got %02h expected %02h", name, got, expected);
                fail_count = fail_count + 1;
            end
        end
    endtask

    task check1(input [255:0] name, input got, input expected);
        begin
            if (got === expected) begin
                $display("PASS %-22s : %b", name, got);
                pass_count = pass_count + 1;
            end else begin
                $display("FAIL %-22s : got %b expected %b", name, got, expected);
                fail_count = fail_count + 1;
            end
        end
    endtask

    task check4(input [255:0] name, input [3:0] got, input [3:0] expected);
        begin
            if (got === expected) begin
                $display("PASS %-22s : %b", name, got);
                pass_count = pass_count + 1;
            end else begin
                $display("FAIL %-22s : got %b expected %b", name, got, expected);
                fail_count = fail_count + 1;
            end
        end
    endtask

    // ----- Test sequence -----------------------------------------------------
    reg [7:0] rx;

    initial begin
        $dumpfile("spichip.vcd");
        $dumpvars(0, spichip_tb);

        // Pulse RSTn low to assert reset, then release it.
        #20;
        RSTn = 1'b0;
        #100;
        @(posedge CLK);
        RSTn = 1'b1;
        #50;

        // ----- Reset state -------------------------------------------------
        // ACTn high, O=1111, status = {ACT,IN0,FRE,SP0,O3..O0} = 0000_1111
        check1("reset_ACTn",     ACTn, 1'b1);
        check4("reset_O",        O,    4'b1111);
        bus_read(1'b1, rx);
        check8("reset_status",   rx,   8'h0F);

        // ----- Control reg: clear O outputs (OWE=1, MWE=0) ------------------
        bus_write(1'b1, 8'b0100_0000);  // OWE=1, O=0000
        #5;
        check4("ctrl_O_to_0000",  O,    4'b0000);
        bus_read(1'b1, rx);
        check8("status_O_to_0000", rx,  8'h00);

        // OWE=0: O should not change even though D[3:0] is different
        bus_write(1'b1, 8'b0000_1111);
        #5;
        check4("ctrl_OWE_gate",   O,    4'b0000);   // unchanged

        // OWE=1 again: set O to 1010
        bus_write(1'b1, 8'b0100_1010);
        #5;
        check4("ctrl_O_to_1010",  O,    4'b1010);

        // ----- Data write triggers SPI transaction -------------------------
        slave_tx = 8'hA5;
        bus_write(1'b0, 8'h3C);
        wait_idle;
        check8("slave_rx_3C",     slave_rx, 8'h3C);
        bus_read(1'b0, rx);
        check8("master_rx_A5",    rx,       8'hA5);

        // ----- Walking ones / inverse -------------------------------------
        slave_tx = 8'h81;
        bus_write(1'b0, 8'h7E);
        wait_idle;
        check8("slave_rx_7E",     slave_rx, 8'h7E);
        bus_read(1'b0, rx);
        check8("master_rx_81",    rx,       8'h81);

        slave_tx = 8'hFF;
        bus_write(1'b0, 8'h00);
        wait_idle;
        check8("slave_rx_00",     slave_rx, 8'h00);
        bus_read(1'b0, rx);
        check8("master_rx_FF",    rx,       8'hFF);

        slave_tx = 8'h00;
        bus_write(1'b0, 8'hFF);
        wait_idle;
        check8("slave_rx_FF",     slave_rx, 8'hFF);
        bus_read(1'b0, rx);
        check8("master_rx_00",    rx,       8'h00);

        // ----- Enable FRE; reads of data reg now trigger transactions ------
        bus_write(1'b1, 8'b1010_0000);  // MWE=1, FRE=1, SP0=0, OWE=0
        bus_read(1'b1, rx);
        check8("status_FRE_set",  rx,   {1'b0, IN0, 1'b1, 1'b0, O});  // ACT=0 idle

        // First FRE read: returns previous RX (0x00) and kicks off a new
        // transaction sending 0x00. Wait for it to complete, then verify.
        slave_tx = 8'h5A;
        bus_read(1'b0, rx);
        check8("fre_read_old_rx", rx,   8'h00);   // previous RX byte
        wait_idle;
        check8("fre_slave_rx_00", slave_rx, 8'h00);

        // Next data-reg read returns 0x5A (the byte the slave sent during the
        // FRE-triggered transaction). It also kicks off ANOTHER transaction.
        slave_tx = 8'hC3;
        bus_read(1'b0, rx);
        check8("fre_read_5A",     rx,   8'h5A);
        wait_idle;
        check8("fre_slave_rx_00b",slave_rx, 8'h00);

        // Disable FRE; subsequent reads should NOT trigger transactions.
        bus_write(1'b1, 8'b1000_0000);  // MWE=1, FRE=0, SP0=0
        // Capture state before/after a read; if no transaction fires, slave_rx
        // stays unchanged.
        slave_tx = 8'hDE;
        slave_rx = 8'hAA;             // sentinel
        bus_read(1'b0, rx);
        check8("nofre_no_trigger_rx", slave_rx, 8'hAA);  // unchanged

        // ----- MWE gate sanity --------------------------------------------
        // With MWE=0, writing D[5:4]=11 should NOT change FRE/SP0.
        bus_write(1'b1, 8'b0011_0000);   // MWE=0, attempted FRE=1, SP0=1
        bus_read(1'b1, rx);
        // FRE should still be 0, SP0 still 0 -> status low 6 bits = O[3:0]=4'b1010
        check8("mwe_gate",        rx,   {1'b0, IN0, 1'b0, 1'b0, O});

        // ----- Summary ----------------------------------------------------
        $display("");
        $display("=================================");
        $display("  PASS: %0d   FAIL: %0d", pass_count, fail_count);
        $display("=================================");

        if (fail_count != 0)
            $display("TEST FAILED");
        else
            $display("TEST PASSED");

        $finish;
    end

    // Safety net so the sim can't hang forever.
    initial begin
        #200000;
        $display("ERROR: timeout");
        $finish;
    end

endmodule
