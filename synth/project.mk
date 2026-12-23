# project.mk - the whole build for a project, for every supported device.
#
# A project is a folder, anywhere, holding ALL of its own files:
#
#   <top>.v       the design
#   <top>_tb.v    its testbench (optional: `make sim`, the ATF15xx socket test
#                 and a GAL `--sequential` test need it)
#   <top>.pins    the pin map
#   Makefile      TOP := <top>
#                 include $(PLD_TOOL)/synth/project.mk
#
# PLD_TOOL is where this repo is. Set it once in your shell's startup file
# (`export PLD_TOOL=/path/to/this/repo`), so no project names a path of yours.
# A project inside this repo (examples/<x>, tests/<x>) sets `PLD_TOOL ?= ../..`
# above the include instead.
#
# Settings a project MAY put in its Makefile, above the include:
#
#   DEVICE := ATF1504AS   the part: ATF1504AS (the default) or ATF1502AS,
#                         programmed over JTAG by the Arduino Nano SVF player
#                         (svf_player/; set SVF_PLAYER_PORT to its serial
#                         port, once, like PLD_TOOL); or a 16V8, 20V8 or 22V10 (GAL...
#                         or ATF...) spelled exactly as `minipro -l` spells the
#                         part in the socket, programmed by the TL866.
#   RTL := a.v b.v        the design's sources (default <top>.v)
#   TEST_ARGS := ...      extra arguments for the socket-test vector generator --
#                         ATF15xx: synth/atf15xx/logicic.py (--sequential,
#                         --repeat N, --park ...); GAL: synth/gal/logicic.py
#                         (--clock-walk N; or --sequential [--repeat N]: the
#                         vectors are the trace the testbench writes to
#                         build/<top>.truth, as on the ATF15xx)
#   TEST_VCC := 3.3       the supply for `make test` (default: minipro's)
#   FIT_ENV := ...        environment for the ATF15xx fitter (tests/spichip uses it)
#
# Every target is typed on the host. The build targets run themselves in a
# yosys-dev container that sees only the project folder and the tool
# (synth/container-make.sh); program, verify and test run on the host, where the
# programmers are, and build what they need first. A project's own extra
# targets belong inside `ifdef IN_CONTAINER`, so that on the host they are passed
# to the container too.

ifndef TOP
$(error put TOP := <top module> in the Makefile, above the include)
endif

TOOL         := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))..)
# The project's Makefile and this file: every build output depends on both, so
# changing DEVICE, TEST_ARGS or the flow itself rebuilds (a timestamp alone
# would call the old outputs up to date).
SETTINGS     := $(firstword $(MAKEFILE_LIST)) $(lastword $(MAKEFILE_LIST))
IN_CONTAINER := $(wildcard /.dockerenv)

DEVICE  ?= ATF1504AS
RTL     ?= $(TOP).v
TB      ?= $(TOP)_tb.v
PINSPEC ?= $(TOP).pins
BUILD   := build
NAME    := $(shell echo '$(TOP)' | tr a-z A-Z)

ATF15XX_DEVICES := ATF1502AS ATF1504AS
GAL_DEVICES     := GAL16V8% GAL20V8% GAL22V10% ATF16V8% ATF20V8% ATF22V10%
ifneq ($(filter $(ATF15XX_DEVICES),$(DEVICE)),)
FAMILY := atf15xx
else ifneq ($(filter $(GAL_DEVICES),$(DEVICE)),)
FAMILY := gal
else
$(error DEVICE := $(DEVICE) is not a part this flow builds. ATF15xx: $(ATF15XX_DEVICES). GAL: a 16V8, 20V8 or 22V10, GAL... or ATF..., as minipro spells it)
endif

SIM_BIN := $(BUILD)/$(TOP)_tb.vvp
VCD     := $(BUILD)/$(TOP).vcd
NETLIST := $(BUILD)/$(TOP)_netlist.v
JSON    := $(BUILD)/$(TOP).json
# A project's own <top>.ys wins; otherwise `make synth` uses the default below.
YS      := $(wildcard $(TOP).ys)

# ----- ATF15xx: yosys word-level front end -> synth/atf-fit -> .jed -> .svf ----
ATF_PACKAGE := TQFP44
ATF_CELLS   := /opt/prjbureau/cells.v
PINSPEC_GEN := $(TOOL)/synth/atf15xx/pinspec.py
WORD_SYNTH  := $(TOOL)/synth/atf15xx/synth_word.ys
WORDS_PY    := $(TOOL)/synth/atf-fit/words.py
FIT_PY      := $(TOOL)/synth/atf-fit/fit.py
FIT_PYTHON  := /opt/prjbureau-venv/bin/python3
# The fitter's own source: without it a fitter change leaves a stale .jed in
# build/ and every check downstream reads the old bitstream.
FIT_SRCS    := $(wildcard $(TOOL)/synth/atf-fit/*.py)
# A `board <name>` line resolves through a map file, so a map edit must re-fit.
BOARDMAPS   := $(wildcard $(TOOL)/boards/*-map.txt) $(wildcard *-map.txt)
PINVH       := $(BUILD)/$(TOP).pinspec.vh
WORDJSON    := $(BUILD)/$(TOP).word.json
PACKJSON    := $(BUILD)/$(TOP).words.json
AF_JED      := $(BUILD)/$(TOP).atf-fit.jed
AF_SVF      := $(BUILD)/$(TOP).atf-fit.svf
# What `make program` / `make verify` put on the part; `make program SVF=<file>`
# programs another build (and then builds nothing).
SVF         ?= $(AF_SVF)
# Programmed over JTAG through the Arduino Nano SVF player (svf_player/), on
# the serial port in SVF_PLAYER_PORT -- a machine setting, like PLD_TOOL.
JTAG_SH     := $(TOOL)/synth/program/nano.sh

# ----- GAL: synth/gal front end -> assembler -> .jed, plus its test vectors ----
GAL_DIR  := $(TOOL)/synth/gal
GAL_SRCS := $(wildcard $(GAL_DIR)/*.py $(GAL_DIR)/devices/*.py)
SOP_JSON := $(BUILD)/sop/$(TOP).json
GAL_JED  := $(BUILD)/$(TOP).jed
ifneq ($(filter --sequential,$(TEST_ARGS)),)
TRUTH    := $(BUILD)/$(TOP).truth
GAL_TEST := $(filter-out --sequential,$(TEST_ARGS)) --trace $(TRUTH)
else
GAL_TEST := $(TEST_ARGS)
endif

TEST_XML := $(BUILD)/$(TOP).logicic.xml
# Who writes the part: minipro, from PATH, told the part's own name.
GAL_MINIPRO := minipro -p $(DEVICE)
MINIPRO_TEST = minipro -p $(NAME) -T $(if $(TEST_VCC),--vcc $(TEST_VCC)) --logicic $(TEST_XML)

.DEFAULT_GOAL := all
.PHONY: help wave clean program verify test

help:
	@echo "$(TOP) on $(DEVICE):"
	@echo "  make          - sim (when there is a testbench) + jed"
	@echo "  make sim      - simulate with iverilog -> $(VCD)"
	@echo "  make synth    - generic yosys synthesis"
	@echo "  make jed      - the programming file(s) in $(BUILD)/"
	@echo "  make program  - build, then program the part"
	@echo "  make verify   - build, then check the part holds this design"
	@echo "  make test     - drive the part in the TL866 socket and compare with the design"
	@echo "  make clean    - delete $(BUILD)/"

wave:
	@echo "Open $(CURDIR)/$(VCD) at https://app.surfer-project.org (drag & drop)."

clean:
	rm -rf $(BUILD)

ifdef IN_CONTAINER
# =============================== in the container ============================

.PHONY: all sim synth jed atf-fit no-testbench

ifeq ($(FAMILY),atf15xx)
SIM_DEPS  := $(PINVH)
SIM_FLAGS := -I $(BUILD)
endif

all: $(if $(wildcard $(TB)),sim) jed

$(BUILD):
	mkdir -p $(BUILD)

no-testbench:
	@echo "make: no testbench $(TB) -- sim, the ATF15xx socket test and TEST_ARGS := --sequential need one" >&2; exit 1

$(SIM_BIN): $(RTL) $(TB) $(SIM_DEPS) $(SETTINGS) | $(BUILD)
	iverilog -g2012 $(SIM_FLAGS) -o $(SIM_BIN) $(RTL) $(TB)

$(VCD): $(SIM_BIN)
	cd $(BUILD) && vvp $(notdir $(SIM_BIN))

sim: $(if $(wildcard $(TB)),$(VCD),no-testbench)
	@echo
	@echo "Simulation complete. Waveform: $(CURDIR)/$(VCD)"

synth: $(RTL) $(YS) $(SIM_DEPS) $(SETTINGS) | $(BUILD)
ifneq ($(YS),)
	yosys -q $(YS)
else
	yosys -q -p "read_verilog -I $(BUILD) $(RTL); hierarchy -top $(TOP); \
	    proc; opt; techmap; opt; write_verilog $(NETLIST); write_json $(JSON); stat"
endif
	@echo
	@echo "Synthesis complete. Netlist: $(NETLIST), JSON: $(JSON)"

ifeq ($(FAMILY),atf15xx)
# pinspec.py validates the .pins against the device and emits $(PINVH).
$(PINVH): $(PINSPEC) $(PINSPEC_GEN) $(BOARDMAPS) $(SETTINGS) | $(BUILD)
	python3 $(PINSPEC_GEN) --device $(DEVICE) --package $(ATF_PACKAGE) \
	    --top $(TOP) --outdir $(BUILD) $(PINSPEC)

# The front end stops BEFORE techmap/abc, so a counter is still a counter when
# the packer sees it; words.py decomposes from the word-level cells.
$(WORDJSON): $(RTL) $(WORD_SYNTH) $(PINVH) $(SETTINGS) | $(BUILD)
	yosys -q -p "\
	    read_verilog -lib $(ATF_CELLS); \
	    read_verilog -I $(BUILD) $(RTL); \
	    hierarchy -top $(TOP); \
	    script $(WORD_SYNTH); \
	    write_json $(WORDJSON)"

$(PACKJSON): $(WORDJSON) $(WORDS_PY)
	python3 $(WORDS_PY) $(WORDJSON) -o $(PACKJSON)

$(AF_JED): $(PACKJSON) $(PINSPEC) $(BOARDMAPS) $(FIT_SRCS) $(SETTINGS)
	$(FIT_ENV) $(FIT_PYTHON) $(FIT_PY) $(PACKJSON) $(PINSPEC) -o $(AF_JED) \
	    --device $(DEVICE) --package $(ATF_PACKAGE)

$(AF_SVF): $(AF_JED) $(SETTINGS)
	pb fuseconv -d $(DEVICE) $(AF_JED) $(AF_SVF)

jed: atf-fit

atf-fit: $(AF_SVF)
	@echo
	@echo "Built for $(DEVICE) / $(ATF_PACKAGE), pins from $(PINSPEC):"
	@echo "  JED:  $(AF_JED)"
	@echo "  SVF:  $(AF_SVF)"
	@echo "  fit report: $(BUILD)/$(TOP)-fit.txt"

else
$(SOP_JSON): $(RTL) $(GAL_SRCS) $(SETTINGS) | $(BUILD)
	python3 $(GAL_DIR)/front.py --top $(TOP) $(RTL) -o $(dir $(SOP_JSON))

$(GAL_JED): $(SOP_JSON) $(PINSPEC) $(GAL_SRCS) $(SETTINGS)
	python3 $(GAL_DIR)/assemble.py $(SOP_JSON) $(PINSPEC) --top $(TOP) \
	    --device $(DEVICE) -o $(GAL_JED)

ifdef TRUTH
# The testbench writes it while the simulation runs.
$(TRUTH): $(if $(wildcard $(TB)),$(VCD),no-testbench) ;
endif

$(TEST_XML): $(SOP_JSON) $(PINSPEC) $(GAL_SRCS) $(SETTINGS) $(TRUTH)
	python3 $(GAL_DIR)/logicic.py $(SOP_JSON) $(PINSPEC) --top $(TOP) \
	    --device $(DEVICE) $(GAL_TEST) -o $(TEST_XML)
	python3 $(GAL_DIR)/rtlcheck.py $(TEST_XML) $(PINSPEC) --json $(SOP_JSON) \
	    --top $(TOP) $(RTL) || { rm -f $(TEST_XML); exit 1; }

jed: $(GAL_JED) $(TEST_XML)
	@echo
	@echo "Built for $(DEVICE):"
	@echo "  JED:  $(GAL_JED)"
	@echo "  test: $(TEST_XML)"
	@echo "  fit report: $(BUILD)/$(TOP)-fit.txt"

atf-fit:
	@echo "make: atf-fit is the ATF15xx flow; $(DEVICE) builds with: make jed" >&2; exit 1
endif

program verify test:
	@echo "make: '$@' runs on the host, where the programmers are -- not in the container" >&2; exit 1

else
# ================================ on the host ================================

FORWARD := $(TOOL)/synth/container-make.sh

ifeq ($(FAMILY),atf15xx)
program:
	$(if $(filter command line,$(origin SVF)),,@$(FORWARD) atf-fit)
	$(JTAG_SH) program $(SVF)

verify:
	$(if $(filter command line,$(origin SVF)),,@$(FORWARD) atf-fit)
	$(JTAG_SH) verify $(SVF)

ifeq ($(DEVICE),ATF1502AS)
# The ATF1502AS is on the DK3 board, which does not go in the TL866 socket.
test:
	@echo "make: no socket test for the $(DEVICE) -- the DK3 board does not go in the TL866; check it on the board" >&2; exit 1
else
# The expectations come from the RTL: the testbench writes build/<top>.truth.
test:
	@$(FORWARD) sim
	python3 $(TOOL)/synth/atf15xx/logicic.py $(PINSPEC) $(BUILD)/$(TOP).truth \
	    --top $(TOP) $(TEST_ARGS) -o $(TEST_XML)
	$(MINIPRO_TEST)
endif

else
program:
	@$(FORWARD) jed
	$(GAL_MINIPRO) -w $(GAL_JED)

verify:
	@$(FORWARD) jed
	$(GAL_MINIPRO) -m $(GAL_JED)

test:
	@$(FORWARD) jed
	$(MINIPRO_TEST)
endif

# Every other goal is a build goal: run it in the container. (None of them may
# be .PHONY here -- make never applies a pattern rule to a phony target.)
$(MAKEFILE_LIST): ;
%::
	@$(FORWARD) $@

endif
