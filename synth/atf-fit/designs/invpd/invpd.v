// invpd - inverter whose output lands on pin 5 (the PD1 special pad, used as
// ordinary I/O): an output on an I/O-capable special pad.

module invpd(input a, output y);
    assign y = ~a;
endmodule
