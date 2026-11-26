// toolcov: reading back an output-only OLMC pin. p12 is tri-state-driven on an
// OLMC pin that has NO feedback path (pins 12/19 are output-only in complex
// mode), yet y reads it back -> assemble.py must reject with a clear message.
module fbbad (input wire a0, a1, a2, inout wire p12, output wire y);
    assign p12 = a1 ? a0 : 1'bz;
    assign y   = p12 & a2;
endmodule
