# UltraFFT Verification Makefile
# ====================================================================
# Standard Targets:
#   make lint                         — Verilator -Wall static lint check
#   make compile [SIM=verilator|questa] — Compile RTL & testbench harness
#   make run TC=<id|name> [SIM=...] [TRACE=1] — Run a single testcase
#   make regress [SUITE=smoke|unit|functional|arithmetic|timing|param_matrix|p0|full] [SIM=...] [TRACE=1]
#   make list                         — List all regression suites & testcases
#   make wave [SIM=verilator|questa]  — Print command to open waveform
#   make clean                        — Remove build & simulation artifacts
# ====================================================================

SIM    ?= verilator
PYTHON ?= python3
SUITE  ?= smoke
TC     ?=
TRACE  ?= 0

QUESTA_BIN ?= /home/devin/altera/25.1std/questa_fse/linux_x86_64
QUESTA_LIC ?= /home/devin/altera/LR-221709_License.dat

TRACE_FLAG := $(if $(filter 1 true yes,$(TRACE)),--trace,)

.PHONY: help
help:
	@echo "UltraFFT Verification Makefile"
	@echo "  make lint                              — Static lint check (Verilator -Wall)"
	@echo "  make compile [SIM=verilator|questa]    — Compile RTL + tb_harness"
	@echo "  make run TC=<id|name> [SIM=...] [TRACE=1] — Run specified testcase (e.g. TC=F-SIG-09)"
	@echo "  make regress SUITE=<suite> [SIM=...]   — Run regression suite (default: SUITE=smoke)"
	@echo "  make list                              — List all suites and testcase IDs"
	@echo "  make wave [SIM=verilator|questa]       — Show waveform viewer command"
	@echo "  make clean                             — Clean build artifacts & logs"

.PHONY: lint
lint:
	verilator --lint-only -Wall -Wno-TIMESCALEMOD --top-module tb_harness -f env.f tb_harness.sv

.PHONY: compile
compile:
ifeq ($(SIM),questa)
	@mkdir -p sim_build
	@rm -rf sim_build/questa_work
	@export PATH="$(QUESTA_BIN):$$PATH" SALT_LICENSE_SERVER="$(QUESTA_LIC)" LM_LICENSE_FILE="$(QUESTA_LIC)"; \
	vlib sim_build/questa_work && \
	vlog -sv -work sim_build/questa_work -f env.f tb_harness.sv
else ifeq ($(SIM),verilator)
	@mkdir -p sim_build/obj_compile
	verilator --cc --build -j 0 -Wall -Wno-TIMESCALEMOD \
		--Mdir sim_build/obj_compile --top-module tb_harness -f env.f tb_harness.sv
else
	@echo "[ERROR] Unsupported SIM=$(SIM). Use SIM=verilator or SIM=questa."
	@exit 1
endif

.PHONY: run
run:
ifndef TC
	@echo "[ERROR] Please specify a testcase via TC=<id|name>, e.g.:"
	@echo "        make run TC=F-SIG-09"
	@echo "        make run TC=test_impulse_offsets SIM=questa TRACE=1"
	@echo "        Run 'make list' to see all available testcases."
	@exit 1
endif
	$(PYTHON) regression/run_regression.py --tc $(TC) --sim $(SIM) $(TRACE_FLAG)

.PHONY: regress
regress:
	$(PYTHON) regression/run_regression.py --suite $(SUITE) --sim $(SIM) $(TRACE_FLAG)

.PHONY: list
list:
	$(PYTHON) regression/run_regression.py --list

.PHONY: wave
wave:
ifeq ($(SIM),questa)
	@WLF=$$(ls -t sim_build/regression/sim/*/*.wlf sim_build/*.wlf 2>/dev/null | head -n 1); \
	if [ -n "$$WLF" ]; then \
		ls -lh "$$WLF"; \
		echo "Open with: vsim -view $(PWD)/$$WLF -do $(PWD)/wave.do &"; \
	else \
		echo "No Questa .wlf waveform found. Run with SIM=questa TRACE=1."; \
	fi
else
	@FST=$$(ls -t sim_build/wave.fst sim_build/regression/sim/*/*.fst 2>/dev/null | head -n 1); \
	if [ -n "$$FST" ]; then \
		ls -lh "$$FST"; \
		echo "Open with: surfer $(PWD)/$$FST &"; \
	else \
		echo "No FST waveform found. Run with SIM=verilator TRACE=1."; \
	fi
endif

.PHONY: clean
clean:
	rm -rf sim_build logs __pycache__ env/__pycache__ tests/__pycache__ regression/__pycache__ results.xml wave.vcd dump.vcd dump.fst transcript vsim.wlf
