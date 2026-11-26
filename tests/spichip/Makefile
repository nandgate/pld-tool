# spichip - a regression design for the fitter: the SPI master controller from
# the spiChip project, frozen here. It fits in 59 of the 64 macrocells.

TOP := spichip

# The fitter settings this design needs to fit:
#   ATF_FIT_WFC_DUAL=1     publish a shared cube as a foldback column, readable
#                          by either face (without it: 65 macrocells of 64)
#   ATF_FIT_CONSTRUCTIVE=1 the constructive placer, which replicates a
#                          published column for each block that reads it (the
#                          z3 model cannot, and is UNSAT here)
#   ATF_FIT_RESTARTS=1000  the placer's randomized restarts; 200 are not enough
#   ATF_FIT_FB_TRIES=8     best of 8 publisher picks: 59 macrocells, not 61
FIT_ENV := ATF_FIT_WFC_DUAL=1 ATF_FIT_CONSTRUCTIVE=1 ATF_FIT_RESTARTS=1000 \
           ATF_FIT_FB_TRIES=8

PLD_TOOL ?= ../..
include $(PLD_TOOL)/synth/project.mk
