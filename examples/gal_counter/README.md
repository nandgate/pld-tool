# gal_counter

A 4-bit up-counter with an asynchronous reset, on a GAL22V10: the `Makefile`
names the part (`DEVICE := ATF22V10C`, as `minipro -l` spells it), and
`cntr.pins` uses the chip's own DIP-24 pin numbers.

Put the part in the TL866II+ socket, then `make program` and `make test`. The
testbench writes the trace `make test` plays (`TEST_ARGS := --sequential`).
