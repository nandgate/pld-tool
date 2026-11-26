# Makefile for gateclk - product-term-clock (PT4) closed-loop test.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := gateclk
# `make test` plays the testbench's trace at the part.
TEST_ARGS := --sequential --repeat 10
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
