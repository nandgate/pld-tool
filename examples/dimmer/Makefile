# Makefile for dimmer - an LED whose brightness is set by a knob (see
# README.md). The build is synth/project.mk -- `make help` lists the targets.

TOP := dimmer

# The fitter's default placer does not finish on this design; the constructive
# placer fits it in seconds.
FIT_ENV := ATF_FIT_CONSTRUCTIVE=1

PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
