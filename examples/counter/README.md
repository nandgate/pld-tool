# counter

A 4-bit counter with synchronous reset, load and enable, and `prime_n`, low
whenever the count is prime. `counter.v`'s header gives the ports.

`make`, `make program`, `make test`: see the top-level README. `make synth`
also runs `counter.ys`, a generic Yosys synthesis, into `build/`.

The clock is the breakout's oscillator (`clk` on DIP 38), so the socket test
cannot step it: the testbench's trace checks reset, load, hold and the prime
decoder, and leaves the rows where the counter is counting unchecked (`x`).
