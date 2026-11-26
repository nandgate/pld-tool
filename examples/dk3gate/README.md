# dk3gate

An ATF1502AS example for Microchip's ATF15XX-DK3 board: the two push buttons
drive the four LEDs through four different gate functions. `dk3gate.v`'s header
has the truth table; the pins, from the kit's user guide, are in `dk3gate.pins`.

`make`, then `make program` with the Nano on the board's JTAG header. Fit
jumpers JPS1 and JPS2, or the buttons are not connected. The board does not go
in the TL866 socket, so there is no `make test`: check the four button states
against the table by eye.
