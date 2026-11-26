# Makefile for stepper - host-clocked closed-loop test.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := stepper
# `make test` plays the testbench's trace at the part.
TEST_ARGS := --sequential --repeat 10
TEST_VCC := 3.3
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
