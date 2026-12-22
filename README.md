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

## Comparison vs. 4× Xilinx LogiCORE FFT v9.1

A single Xilinx FFT v9.1 (*Pipelined, Streaming I/O*) core processes **1 sample/clock**. Matching UltraFFT's **4 samples/clock** continuous throughput at the same clock rate requires instantiating **4× Xilinx FFT IP** cores plus a 4-to-1 / 1-to-4 ping-pong frame serializer/deserializer buffer.

*(16-bit data `fix16_12`, 16-bit phase factor, Scaled Convergent Rounding, Natural Order Output, 184.32 MHz clock → 737.28 MSPS)*

| FFT Size ($N$) | Metric | **UltraFFT v1.0** (100% Ping-Pong) | **4× Xilinx FFT v9.1** (+ Frame Mux) | Advantage |
| :---: | :--- | :---: | :---: | :--- |
| **256** | Latency (cycles) | **221** | ~880 *(+64 mux)* | **~75% lower** |
| | BRAM36 / DSP48 | 14.5 / 36 | ~9 / 36 | Same DSP, 4× lower latency |
| **1024** | Latency (cycles) | **749** | ~3,170 *(+256 mux)* | **~76% lower** |
| | BRAM36 / DSP48 | **18.0** / 48 | ~26 / 48 | **~30% less BRAM**, same DSP |
| **4096** | Latency (cycles) | **2,861** | **12,441** *(+1,024 mux)* | **77.0% lower** |
| | BRAM36 / DSP48 | **71.0** / 60 | ~84 / 60 | **~15% less BRAM**, same DSP |
| **16384** | Latency (cycles) | **11,273** | **49,324** *(+4,096 mux)* | **77.1% lower (4.4× faster)** |
| | BRAM36 / DSP48 | 328.0 / 72 *(128 / 63¹)* | **313** / **72** *(Vivado measured)* | Comparable BRAM/DSP *(−59% BRAM¹)* |
| | NMSE (Gaussian) | **-73.56 dB** ($< 4$ LSB) | **-73.76 dB** ($\le 4$ LSB) | Equivalent precision |
| **General** | Source & Portability | **Open-source SV (FPGA/ASIC)** | Closed-source Xilinx-only | No external frame mux needed |

> ¹ Single-buffer 50% duty-cycle + 3-multiplier Gauss complex multiply variant measured on Virtex-7 (`xc7vx690t-ffg1927`): **128 BRAM36, 63 DSP48**. See [docs/UltraFFT_IP_Guide.md](docs/UltraFFT_IP_Guide.md#63-comparison-with-4-xilinx-logicore-fft-v91) for detailed breakdown and assumptions.

---

## Repository Layout

```text
UltraFFT/
├── README.md                        # Project overview (English, default)
├── README.zh-CN.md                  # Project overview (Simplified Chinese)
├── docs/
│   ├── UltraFFT_IP_Guide.md         # IP Reference Guide (English)
│   ├── UltraFFT_IP_Guide.zh-CN.md   # IP Reference Guide (Chinese)
│   ├── images/
│   │   └── ultra_fft_gui.png        # IP Configurator GUI preview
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

Launch the Vivado-style PyQt5 IP Configurator (`python3 tools/ultra_fft_gui.py`) to inspect live port widths, latency, and BRAM/DSP estimates before generating RTL, or run the CLI generator directly:

![UltraFFT IP Configurator GUI](docs/images/ultra_fft_gui.png)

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
