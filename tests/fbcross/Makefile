# Makefile for fbcross - combinational closed-loop test.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := fbcross
# `make test` plays the testbench's trace at the part.
TEST_ARGS := --repeat 40
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
