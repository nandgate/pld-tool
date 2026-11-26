// inv25 - inverter whose output lands on pin 25 (pad M46 / MC46), the sole
// bonded pad whose oe_mux/o_mux/d_mux/dfast_mux fields are ABSENT from
// prjbureau's database.json. Checks the reconstructed MC46 fields.

module inv25(input a, output y);
    assign y = ~a;
endmodule
