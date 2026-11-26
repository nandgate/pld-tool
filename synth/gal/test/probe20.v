// probe20 — GAL20V8 simple-mode bit-exact probe: single literal per OLMC.
module probe20 (
    input  wire a0, a1, a2, a3, a4, a5, a6, a7,
    output wire o0, o1, o2, o3, o4, o5, o6, o7
);
    assign o0=a0; assign o1=a1; assign o2=a2; assign o3=a3;
    assign o4=a4; assign o5=a5; assign o6=a6; assign o7=a7;
endmodule
