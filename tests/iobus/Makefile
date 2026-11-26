# Makefile for iobus - bidirectional bus closed-loop test.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := iobus
# `make test` plays the testbench's trace: the io pads switch between driven
# and checked row by row (synth/atf15xx/logicic.py, "io PADS").
TEST_ARGS := --sequential --repeat 5
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
