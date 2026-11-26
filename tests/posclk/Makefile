# Makefile for posclk - a falling-edge register.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := posclk
# `make test` plays the 12-row trace 500 times. This is the rising-edge control
# for negclk: it passes at 5 V.
TEST_ARGS := --sequential --repeat 500
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
