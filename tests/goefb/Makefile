# Makefile for goefb - a GOE net driven from a macrocell.
# The build is synth/project.mk -- `make help` lists the targets.
#
# `make program` and `make test` are the fit as the RTL says: the four pads
# enabled by the OE pin. The probe patches that fit so
# GOE1 is driven from EN's macrocell (MC11, DIP 7) instead:
#   make atf-fit
#   docker exec yosys-dev bash -lc 'cd /share/tests/goefb && python3 goefb_build.py'
#   make program SVF=build/goefb_off.svf
#   python3 goefb_vectors.py && minipro -p GOEFB -T --logicic build/goefb.probe.xml
# The probe passes 160 vectors; build/goefb_on.svf (GOE1.invert flipped) must fail.

TOP := goefb
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
