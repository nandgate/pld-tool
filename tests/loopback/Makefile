# Makefile for loopback - combinational closed-loop test.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := loopback
# `make test` plays the testbench's trace at the part, and with --park z it
# also expects every unused I/O pad to float: the check that the fitter leaves
# unused pads undriven.
TEST_ARGS := --repeat 500 --park z
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
