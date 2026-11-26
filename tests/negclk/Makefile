# Makefile for negclk - a falling-edge register.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := negclk
# `make test` plays the 12-row trace 500 times. At 5 V this design is expected
# to flag some rows: it measures how a falling-edge register behaves in the socket.
TEST_ARGS := --sequential --repeat 500
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
