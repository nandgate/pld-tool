# Makefile for drivetest - combinational closed-loop test.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := drivetest
# `make test` plays the testbench's trace at the part.
TEST_ARGS := --repeat 1280
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
