# Makefile for negauto - a falling-edge register.
# The build is synth/project.mk -- `make help` lists the targets.

TOP := negauto
# No `make test`: Q and S are `auto` on purpose, and the socket-test generator
# refuses `auto` rows (an unplaced signal has no pin to drive or check).
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
