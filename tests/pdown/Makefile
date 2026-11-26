# Makefile for pdown - combinational closed-loop test.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := pdown
# `make test` plays the testbench's trace at the part.
TEST_ARGS := --sequential --repeat 500
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
