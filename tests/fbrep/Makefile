# Makefile for fbrep - one foldback column read from three blocks.
# The build is synth/project.mk -- `make help` lists the targets.
#
# TWO BITSTREAMS. The replicated one is built from the cover specified in
# synth/atf-fit/designs/fbrep/fbrep.py: three copies of the published column,
# one in each reading block.
#   make replicated                                -> build/fbrep.replicated.svf
#   make program SVF=build/fbrep.replicated.svf
# `make atf-fit` and a plain `make program` build fbrep.v instead, which the
# packer inlines: no column, no copies. That proves the function, not
# replication. `make test` checks either one (same function, same pins).

TOP := fbrep
# `make test` plays the testbench's trace at the part.
TEST_ARGS := --repeat 500
PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk

ifdef IN_CONTAINER
.PHONY: replicated

REP_PY  := $(TOOL)/synth/atf-fit/designs/fbrep/fbrep.py
REP_JED := $(BUILD)/$(TOP).replicated.jed
REP_SVF := $(BUILD)/$(TOP).replicated.svf

$(REP_JED): $(REP_PY) $(FIT_SRCS) $(SETTINGS) | $(BUILD)
	$(FIT_PYTHON) $(REP_PY) -o $(REP_JED)

$(REP_SVF): $(REP_JED)
	pb fuseconv -d $(DEVICE) $(REP_JED) $(REP_SVF)

replicated: $(REP_SVF)
	@echo
	@echo "The replicated bitstream: $(REP_SVF)"
	@echo "  make program SVF=$(REP_SVF)"
endif
