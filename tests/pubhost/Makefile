# Makefile for pubhost - foldback PUBLISHER on a tri-state / PT-clocked HOST.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := pubhost
# `make test` plays the testbench's trace at the part.
TEST_ARGS := --sequential --repeat 5
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
