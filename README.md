# UltraFFT

English | [简体中文](README.zh-CN.md)

**Authors:** Devin & Gemini

**UltraFFT** is an open-source, parameterized **4-way parallel Radix-4 pipelined streaming FFT IP core** written in SystemVerilog. Built on a conflict-free 4-bank overlapped ping-pong memory architecture, it sustains **4 complex samples per clock cycle** with 100% continuous back-to-back streaming throughput, paired with a **bit-accurate (0 LSB)** Python fixed-point reference model and a repeatable Cocotb verification & regression framework.

- **IP Reference Guide (Xilinx IP Style):** [docs/UltraFFT_IP_Guide.md](docs/UltraFFT_IP_Guide.md) ([简体中文](docs/UltraFFT_IP_Guide.zh-CN.md))
- **Verification Testplan (36 Test Cases across 6 Dimensions):** [docs/verification/testplan.md](docs/verification/testplan.md) ([简体中文](docs/verification/testplan.zh-CN.md) | [CSV](docs/verification/testplan.csv))

---

## Key Features

- **4-Way Parallel Continuous Streaming:** Processes 4 complex samples every clock cycle with zero inter-frame bubbles (e.g., **737.28 MSPS** at 184.32 MHz).
- **Parameterized RTL Generation:** Generates vendor-neutral SystemVerilog for any $N = 4^m$ ($m \ge 2$, e.g., `16`, `64`, `256`, `1024`, `4096`, `16384`), configurable `DATA_WIDTH`, `TW_WIDTH` (`Q2.(TW_WIDTH-2)`), `ROUND_MODE` (`CONVERGENT` / `HALF_UP` / `TRUNCATE`), and optional radix-4 digit reversal (`ENABLE_BIT_REV`).
- **Low Latency & High Accuracy:** 16384-point natural-order latency is only **11,273 cycles** (77% lower than serial FFT IP) with **-73.56 dB** complex Gaussian NMSE ($< 4$ LSB, matching Xilinx FFT IP v9.1).
- **Bit-Accurate Fixed-Point Model:** [model/ultra_fft.py](model/ultra_fft.py) matches RTL simulation output to **0 LSB**.
- **Multi-Simulator Verification:** Unified `Makefile` supporting **Verilator** and **Questa (ModelSim)** with Cocotb test suites and repeatable regression lists.

---

## Repository Layout

```text
UltraFFT/
├── README.md                        # Project overview (English, default)
├── README.zh-CN.md                  # Project overview (Simplified Chinese)
├── docs/
│   ├── UltraFFT_IP_Guide.md         # IP Reference Guide (English)
│   ├── UltraFFT_IP_Guide.zh-CN.md   # IP Reference Guide (Chinese)
│   └── verification/
│       ├── testplan.md              # Structured verification testplan (English)
│       ├── testplan.zh-CN.md        # Structured verification testplan (Chinese)
│       └── testplan.csv             # Machine-readable testplan table
├── model/
│   ├── ultra_fft.py                 # Floating-point & bit-accurate fixed-point RM
│   └── testbench.py                 # Algorithmic OFDM simulation & plotting
├── rtl/
│   ├── rtl_generator/               # Parameterized SystemVerilog RTL generators
│   │   ├── top.py                   # CLI generator entry point
│   │   ├── gen_ultra_fft_top.py
│   │   ├── gen_ultra_fft_stage.py
│   │   ├── gen_ultra_fft_commutator.py
│   │   ├── gen_ultra_fft_butterfly.py
│   │   ├── gen_ultra_fft_tw_rom.py
│   │   └── gen_ultra_fft_bit_rev.py
│   └── ultra_fft_*.sv               # Generated default 16384-pt SystemVerilog RTL
├── tools/
│   └── ultra_fft_gui.py             # Vivado-style PyQt5 IP Configurator GUI
└── verification/
    ├── env/                         # Cocotb RM, Scoreboard, Stimulus Gen, BFM
    ├── tests/                       # Unit & top-level Cocotb test suites
    ├── regression/                  # Regression suite definitions & runner
    │   ├── regression_list.json
    │   └── run_regression.py
    ├── tb_harness.sv                # Parameterized Cocotb top-level harness
    ├── wave.do                      # Questa analog waveform layout script
    ├── env.f                        # RTL file list
    └── Makefile                     # lint / compile / run / regress / list / wave / clean
```

---

## Quick Start

### 1. Generate Custom IP RTL (GUI or CLI)

```bash
# Option A: Launch Vivado-style PyQt5 IP Configurator GUI
python3 tools/ultra_fft_gui.py

# Option B: Generate via CLI (default 16384-pt, 16-bit data/twiddle Q2.14, CONVERGENT)
python3 rtl/rtl_generator/top.py

# Custom CLI example: 4096-pt, 16-bit data, 18-bit twiddle, digit-reversal bypassed
python3 rtl/rtl_generator/top.py --fft-point 4096 --data-width 16 --tw-width 18 --no-bit-rev --out-dir rtl_4096
```

### 2. Compile, Run Testcases & Regressions

`verification/Makefile` provides a unified interface supporting `SIM=verilator` (default) and `SIM=questa`:

```bash
cd verification

# Static lint check (Verilator -Wall)
make lint

# Compile RTL + tb_harness
make compile                          # Default: Verilator
make compile SIM=questa               # Questa (vlog -sv)

# List all available testcases and regression suites
make list

# Run a specific testcase (TC accepts test ID or cocotb testcase function name)
make run TC=F-SIG-09                            # 16384-pt OFDM test (Verilator)
make run TC=F-SIG-09 SIM=questa TRACE=1         # Questa with .wlf waveform dump
make run TC=test_impulse_offsets TRACE=1        # Run by testcase name with .fst dump

# Run repeatable regression suites (smoke / unit / functional / arithmetic / timing / param_matrix / p0 / full)
make regress SUITE=smoke
make regress SUITE=full SIM=questa

# Print waveform viewer command & clean artifacts
make wave SIM=questa
make clean
```

> Before running Cocotb testcases for the first time, install `cocotb` and `numpy` in `verification/.venv`:
> ```bash
> python3 -m venv verification/.venv
> verification/.venv/bin/pip install cocotb numpy
> ```
