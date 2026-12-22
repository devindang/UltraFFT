# UltraFFT v1.0 — IP Reference Guide

English | [简体中文](UltraFFT_IP_Guide.zh-CN.md)

**Authors:** Devin & Gemini

> **4-Way Parallel Radix-4 Pipelined Streaming Fast Fourier Transform IP**
>
> Structured following AMD/Xilinx *Fast Fourier Transform v9.1* (UG958 / PG109) documentation conventions (v1.0 concise edition).

---

## 1. Overview

**UltraFFT** is an open-source, parameterized **4-way parallel Radix-4 pipelined FFT IP core** targeting high-throughput real-time DSP workloads (wideband spectrum sensing, 5G-NR / LTE OFDM transceivers, radar, and satellite communications).

Unlike conventional serial FFT IP cores (1 sample/clock), UltraFFT combines a conflict-free 4-bank memory mapping with overlapped ping-pong pipelining to accept and emit **4 complex samples every clock cycle**, delivering **4x throughput** at the same clock frequency while dramatically reducing end-to-end latency.

### Key Features

- **4-Way Parallel Continuous Streaming:** Processes 4 complex samples per clock cycle (e.g., **737.28 MSPS** at 184.32 MHz) with **100% duty-cycle back-to-back frame streaming** (zero inter-frame gaps required).
- **Parameterized RTL Generation:** Configurable via `rtl/rtl_generator/top.py`:
  - Transform length $N = 4^m$ ($m \ge 2$: `16`, `64`, `256`, `1024`, `4096`, `16384`, ...)
  - Sample bit width `DATA_WIDTH` (`4` to `32` bits, default `16`)
  - Phase factor (twiddle) bit width `TW_WIDTH` (`4` to `32` bits, default `16`, format `Q2.(TW_WIDTH-2)`)
  - Rounding mode `ROUND_MODE`: `CONVERGENT` (round-half-to-even, default), `HALF_UP`, or `TRUNCATE`
  - Optional radix-4 digit reversal `ENABLE_BIT_REV` (natural order vs. digit-reversed order)
- **Per-Stage Dynamic Scaling:** Independent 2-bit right-shift scaling (`0`/`1`/`2`/`3` bits) per radix-4 stage via `cfg_scale`, with per-stage overflow indicators (`sts_ovflo_stg`).
- **Bit-Accurate Fixed-Point Simulation Model:** Python reference model ([model/ultra_fft.py](../model/ultra_fft.py)) matching RTL output to **0 LSB**.
- **Vendor-Neutral & Synthesis-Friendly:** Pure standard SystemVerilog with synchronous reset, BRAM-friendly ping-pong simple dual-port memories, and quarter-wave symmetry twiddle ROMs.

---

## 2. Theory of Operation & Architecture

### 2.1 Mathematical Definition

UltraFFT computes the scaled $N$-point forward Discrete Fourier Transform (DFT):

$$
X[k] = \frac{1}{S} \sum_{n=0}^{N-1} x[n]\, W_N^{nk}, \quad W_N = e^{-j\frac{2\pi}{N}}, \quad k = 0, 1, \dots, N-1
$$

where the total scaling factor is $S = 2^{\sum_{s=0}^{M-1} \text{scale}_s}$ and $M = \log_4(N)$ is the number of radix-4 compute stages.

### 2.2 Pipeline Architecture

UltraFFT implements a **Radix-4 Decimation-in-Frequency (DIF)** pipeline consisting of $M = \log_4(N)$ cascaded compute stages (`ultra_fft_stage`) followed by an optional digit-reversal stage (`ultra_fft_bit_rev`):

```mermaid
flowchart LR
    IN["din [4 lanes]<br/>din_vld / din_start"] --> REGIN["Input Reg"]
    REGIN --> ST0["Stage 0<br/>Commutator + TW ROM + R4 BTF"]
    ST0 --> ST1["Stage 1<br/>Commutator + TW ROM + R4 BTF"]
    ST1 --> DOTS["..."]
    DOTS --> STM["Stage M-1<br/>Commutator + R4 BTF<br/>(TW = 1, No ROM)"]
    STM --> REV["Bit-Reverse<br/>(Optional: ENABLE_BIT_REV)"]
    REV --> REGOUT["Output Reg"]
    REGOUT --> OUT["dout [4 lanes]<br/>dout_vld / dout_start"]
```

Internal stage structure:
1. **Conflict-Free 4-Bank Commutator (`ultra_fft_commutator`):** Applies Xie & Fu modulo-4 barrel-shift bank mapping across four simple dual-port RAM banks so all 4 butterfly operands are fetched simultaneously without bank conflicts. Overlapped read-after-write (`RD_SIGN`) minimizes latency, while ping-pong double buffering sustains 100% continuous back-to-back streaming.
2. **Quarter-Wave Twiddle ROM (`ultra_fft_tw_rom`):** Stores only the first quadrant ($N/4$ entries) and reconstructs all 4 quadrants in a 2-cycle synchronous pipeline. The final stage (`STAGE == M - 1`) has $W_N^0 = 1$ and automatically bypasses twiddle ROM instantiation.
3. **Radix-4 Butterfly (`ultra_fft_btf`):** 3-cycle synchronous pipeline (add/sub matrix → full-precision complex multiply with lane-0 alignment → registered rounding and saturation).
4. **Radix-4 Digit Reversal (`ultra_fft_bit_rev`):** Reorders digit-reversed stage outputs into natural frequency bin order $X[0], X[1], \dots, X[N-1]$ using the same conflict-free 4-bank ping-pong architecture.

---

## 3. Port Descriptions

Top-level module: `ultra_fft_top` ([rtl/ultra_fft_top.sv](../rtl/ultra_fft_top.sv)).

| Port | Direction | Width | Polarity / Description |
| :--- | :---: | :---: | :--- |
| `clk` | Input | 1 | System clock (rising-edge triggered) |
| `rst` | Input | 1 | Synchronous reset, active-high (minimum 2 clock cycles recommended) |
| `din` | Input | `DATA_WIDTH * 2 * 4` | 4-lane packed complex input bus (format in Section 3.1) |
| `din_vld` | Input | 1 | Input data valid, active-high (continuous for $N/4$ cycles per frame) |
| `din_start` | Input | 1 | Frame start pulse asserted for 1 cycle on beat 0 ($n=0..3$); optional on continuous frames |
| `cfg_scale` | Input | `2 * NUM_STAGES` | Per-stage scaling schedule; stage $s$ uses `cfg_scale[2*s +: 2]` |
| `dout` | Output | `DATA_WIDTH * 2 * 4` | 4-lane packed complex output bus (same layout as `din`) |
| `dout_vld` | Output | 1 | Output data valid, active-high (continuous for $N/4$ cycles per frame) |
| `dout_start` | Output | 1 | Output frame start pulse aligned with beat 0 ($k=0..3$) of each frame |
| `sts_ovflo_stg` | Output | `NUM_STAGES` | Per-stage instantaneous overflow flags (`sts_ovflo_stg[s] == 1` when stage $s$ saturates) |
| `sts_ovflo` | Output | 1 | Global overflow flag (`\|sts_ovflo_stg`) |

### 3.1 Bus Bit-Packing Layout (`DATA_WIDTH = W`, 16-bit example = 128 bits)

On cycle $t$ ($t = 0, 1, \dots, N/4 - 1$), the bus carries 4 consecutive samples $x[4t] \dots x[4t+3]$ (or $X[4t] \dots X[4t+3]$ on natural-order output), packed as signed two's complement `{imag, real}`:

| Bit Slice (`DATA_WIDTH = W`) | 16-bit Example | Field |
| :--- | :--- | :--- |
| `[W-1 : 0]` | `[15:0]` | Lane 0 Real `Re(x[4t + 0])` (signed) |
| `[2W-1 : W]` | `[31:16]` | Lane 0 Imag `Im(x[4t + 0])` (signed) |
| `[3W-1 : 2W]` | `[47:32]` | Lane 1 Real `Re(x[4t + 1])` (signed) |
| `[4W-1 : 3W]` | `[63:48]` | Lane 1 Imag `Im(x[4t + 1])` (signed) |
| `[5W-1 : 4W]` | `[79:64]` | Lane 2 Real `Re(x[4t + 2])` (signed) |
| `[6W-1 : 5W]` | `[95:80]` | Lane 2 Imag `Im(x[4t + 2])` (signed) |
| `[7W-1 : 6W]` | `[111:96]` | Lane 3 Real `Re(x[4t + 3])` (signed) |
| `[8W-1 : 7W]` | `[127:112]` | Lane 3 Imag `Im(x[4t + 3])` (signed) |

---

## 4. Configuration Parameters & Scaling Schedule

### 4.1 IP Generator GUI & RTL Parameters

Customize and generate RTL either interactively via the Vivado-style PyQt5 GUI ([tools/ultra_fft_gui.py](../tools/ultra_fft_gui.py)) or via CLI ([rtl/rtl_generator/top.py](../rtl/rtl_generator/top.py)):

```bash
python3 tools/ultra_fft_gui.py
```

| Generator CLI Flag | RTL Parameter | Allowed Range | Default | Description |
| :--- | :--- | :--- | :---: | :--- |
| `--fft-point` | `FFT_POINT` | $4^m$ ($m \ge 2$) | `16384` | Transform length (`16`, `64`, `256`, `1024`, `4096`, `16384`, ...) |
| `--data-width` | `DATA_WIDTH` | `4 ~ 32` | `16` | Signed bit width of real/imaginary sample components |
| `--tw-width` | `TW_WIDTH` | `4 ~ 32` | `16` | Twiddle factor bit width in `Q2.(TW_WIDTH-2)` |
| `--round-mode` | *(gen-time)* | `CONVERGENT` / `HALF_UP` / `TRUNCATE` | `CONVERGENT` | Butterfly output rounding mode |
| `--no-bit-rev` | `ENABLE_BIT_REV` | `1'b1` / `1'b0` | `1'b1` | `1`: natural order; `0`: bypass digit reversal to save latency/BRAM |
| `--out-dir` | — | Any path | `rtl/` | Output directory for generated `.sv` files |

```bash
# Default 16384-pt, 16-bit data/twiddle, convergent rounding, natural-order output
python3 rtl/rtl_generator/top.py

# Custom 4096-pt, 16-bit data, 18-bit twiddle, digit-reversal bypassed
python3 rtl/rtl_generator/top.py --fft-point 4096 --data-width 16 --tw-width 18 --no-bit-rev --out-dir rtl_4096
```

### 4.2 Scaling Schedule `cfg_scale` (Analogous to Xilinx `SCALE_SCH`)

`cfg_scale` has width `2 * NUM_STAGES`; each 2-bit slice selects the right-shift for stage $s$:
- `2'b00`: shift by 0 ($\div 1$)
- `2'b01`: shift by 1 ($\div 2$)
- `2'b10`: shift by 2 ($\div 4$, guarantees zero overflow for radix-4 butterfly growth)
- `2'b11`: shift by 3 ($\div 8$)

**Common 16384-Point (7-Stage, 14-bit) Presets:**

| Use Case | `cfg_scale` (MSB→LSB: Stage 6..0) | Total Scaling | Recommended Signals |
| :--- | :--- | :---: | :--- |
| **Unitary / 5G-NR OFDM** | `14'b01_01_01_01_01_01_01` (`14'h1555`) | $1/2^7 = 1/\sqrt{N}$ | Gaussian noise, OFDM communications (recommended) |
| **Conservative Overflow-Free** | `14'b10_10_10_10_10_10_10` (`14'h2AAA`) | $1/2^{14} = 1/N$ | Full-scale DC or single-tone inputs |
| **Unscaled** | `14'b00_00_00_00_00_00_00` (`14'h0000`) | $1$ | Impulse tests or small-amplitude signals |

---

## 5. Fixed-Point Arithmetic & Bit-Accurate Simulation Model

### 5.1 Fixed-Point Representation & Internal Bit Growth

1. **Sample Format:** User-selectable binary point `FRAC_LEN` (typical `DATA_WIDTH = 16, FRAC_LEN = 12`, i.e., `fix16_12`, range $[-8.0,\; +8.0 - 2^{-12}]$). Because the RTL operates directly on signed two's complement integers with shift-and-round, any `Q(W-F).F` interpretation is natively supported.
2. **Twiddle Factor Format (`Q2.(TW_WIDTH-2)`):** For `TW_WIDTH = 16`, twiddles use `fix16_14` (scale $2^{14} = 16384$):
   - $+1.0$ is represented exactly as `+16384` (`16'h4000`) and $-1.0$ as `-16384` (`16'hC000`), avoiding the `32767/32768` gain error and negation overflow of `Q1.15`.
3. **Full-Precision Butterfly Datapath:**
   - Radix-4 add/sub matrix: `SUM_WIDTH = DATA_WIDTH + 2` (18 bits for 16-bit input, zero overflow)
   - Complex multiply-accumulate: `PROD_WIDTH = SUM_WIDTH + TW_WIDTH + 1` (35 bits for 16-bit input/twiddle, zero overflow)
   - Post-butterfly shift:
     - Lane 0 (no multiply): `shift_add = scale`
     - Lanes 1, 2, 3 (post-multiply): `shift_mul = (TW_WIDTH - 2) + scale`
4. **Rounding & Saturation:**
   - `CONVERGENT` (default): unbiased round-half-to-even, matching IEEE-754 and Xilinx FFT IP v9.1.
   - `HALF_UP`: add $2^{\text{shift}-1}$ then arithmetic right shift.
   - `TRUNCATE`: arithmetic right shift.
   - **Symmetric Saturation:** Values outside $[-2^{W-1},\; 2^{W-1}-1]$ clamp to `MIN_NEG` / `MAX_POS` and assert `sts_ovflo_stg[s]` on that clock cycle.

### 5.2 Bit-Accurate Python Reference Model ([model/ultra_fft.py](../model/ultra_fft.py))

[model/ultra_fft.py](../model/ultra_fft.py) implements a vectorized **bit-exact** fixed-point model (`fixed_point=True`, verified **0 LSB** difference against both Verilator and Questa RTL simulations) alongside a floating-point architectural mode (`fixed_point=False`).

#### Primary APIs
- `UltraFFTConfig(fft_point, data_width, frac_len, tw_width, round_mode)`
- `float_to_fixed_int(x, cfg)` — quantizes complex floats to RTL-equivalent signed integers `(re_int, im_int)`
- `ultra_fft(x, cfg, apply_rev=True, fixed_point=False, scale_sch=None)` — returns `(4, N/4)` parallel-bank array
- `ultra_fft_1d(x, cfg, apply_rev=True, fixed_point=False, scale_sch=None)` — returns 1D length-$N$ array

#### Example Usage

```python
import numpy as np
from model.ultra_fft import UltraFFTConfig, float_to_fixed_int, ultra_fft_1d

cfg = UltraFFTConfig(
    fft_point=16384,
    data_width=16,
    frac_len=12,
    tw_width=16,
    round_mode="CONVERGENT",
)
scale_sch = [1] * cfg.num_stages  # 1/2 per stage -> total 1/128

rng = np.random.default_rng(0)
x = rng.standard_normal(cfg.fft_point) + 1j * rng.standard_normal(cfg.fft_point)
re_i, im_i = float_to_fixed_int(x, cfg)
x_q = (re_i + 1j * im_i) / cfg.scale

# Bit-accurate fixed-point prediction (0 LSB vs RTL)
y_fix = ultra_fft_1d(x_q, cfg, apply_rev=True, fixed_point=True, scale_sch=scale_sch)

# Compare against double-precision FFT
y_ref = np.fft.fft(x_q) / (1 << sum(scale_sch))
err_lsb = np.abs(y_fix - y_ref) * cfg.scale
nmse_db = 10 * np.log10(np.mean(np.abs(y_fix - y_ref)**2) / np.mean(np.abs(y_ref)**2))
print(f"Max error: {np.max(err_lsb):.2f} LSB, NMSE: {nmse_db:.3f} dB")
```

---

## 6. Timing, Latency & Throughput

### 6.1 Streaming Protocol

- **Frame Length:** $N/4$ continuous valid cycles (`din_vld = 1`), with `din_start = 1` on beat 0.
- **Back-to-Back Continuous Frames:** Subsequent frames may start immediately on the next cycle with zero idle cycles; `dout_vld` stays continuously high and `dout_start` pulses every $N/4$ cycles.
- **Inter-Frame Idle Gaps:** Arbitrary idle periods (`din_vld = 0`) between frames are supported.

### 6.2 Exact Cycle Latency (`din_start` sampling edge → `dout_start` output edge)

- Without digit reversal (`ENABLE_BIT_REV = 0`):
  $$L_{\text{no\_rev}} = 1 + \sum_{s=0}^{M-1}\text{RD\_SIGN}_s + 12(M - 1) + 9 + 1$$
- With digit reversal (`ENABLE_BIT_REV = 1`):
  $$L_{\text{rev}} = L_{\text{no\_rev}} + \text{RD\_SIGN}_{\text{rev}} + 6$$

| `FFT_POINT` ($N$) | Stages ($M$) | Frame Cycles ($N/4$) | Latency (`ENABLE_BIT_REV=0`) | Latency (`ENABLE_BIT_REV=1`) | Throughput |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 16 | 2 | 4 | 29 cycles | 38 cycles | 4 samples/clk |
| 64 | 3 | 16 | 62 cycles | 80 cycles | 4 samples/clk |
| 256 | 4 | 64 | 158 cycles | 221 cycles | 4 samples/clk |
| 1024 | 5 | 256 | 506 cycles | 749 cycles | 4 samples/clk |
| 4096 | 6 | 1024 | 1,862 cycles | 2,861 cycles | 4 samples/clk |
| **16384** | **7** | **4096** | **7,250 cycles** | **11,273 cycles** | **4 samples/clk** |

> Compared with Xilinx serial 16384-pt FFT IP v9.1 (49,324 cycles latency, 1 sample/clk), UltraFFT reduces latency by **77.1%** and increases throughput by **4x**.

### 6.3 Comparison with 4× Xilinx LogiCORE FFT v9.1

Because Xilinx FFT IP v9.1 (*Pipelined, Streaming I/O*) processes only **1 sample/clock**, achieving UltraFFT's **4 samples/clock** continuous streaming rate at the same clock frequency (e.g., 184.32 MHz → 737.28 MSPS) requires multiplexing **4× Xilinx FFT IP** cores in a ping-pong frame-interleaved array plus an external 4-to-1 / 1-to-4 frame buffer (width `128-bit`, depth `N` samples).

**Benchmark Conditions:** 16-bit data (`fix16_12`), 16-bit phase factors, Scaled Convergent Rounding, Natural Order Output, Xilinx 7-Series (`xc7vx690t-ffg1927`) reference.

| Transform Length ($N$) | Architecture | Throughput (@184.32 MHz) | Core Latency (cycles / µs) | Est. BRAM36K | DSP48 | LUT / FF (Est.) |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| **256** | **UltraFFT v1.0** (100% Ping-Pong) | 737.28 MSPS (4/clk) | **221** / **1.20 µs** | 14.5 | **36** | ~4.8k / ~6.6k |
| | 4× Xilinx FFT v9.1 (+ Mux Buf) | 737.28 MSPS (4/clk) | ~880 (+64) / ~5.12 µs | ~9 *(4×2 + 1)* | 36 *(4×9)* | ~4×1.4k / ~4×2.2k |
| **1024** | **UltraFFT v1.0** (100% Ping-Pong) | 737.28 MSPS (4/clk) | **749** / **4.06 µs** | **18.0** | **48** | ~6.0k / ~8.1k |
| | 4× Xilinx FFT v9.1 (+ Mux Buf) | 737.28 MSPS (4/clk) | ~3,170 (+256) / ~18.59 µs | ~26 *(4×6 + 2)* | 48 *(4×12)* | ~4×1.9k / ~4×2.9k |
| **4096** | **UltraFFT v1.0** (100% Ping-Pong) | 737.28 MSPS (4/clk) | **2,861** / **15.52 µs** | **71.0** | **60** | ~7.2k / ~9.7k |
| | 4× Xilinx FFT v9.1 (+ Mux Buf) | 737.28 MSPS (4/clk) | **12,441** (+1,024) / ~73.05 µs | ~84 *(4×19 + 8)* | 60 *(4×15)* | ~4×2.4k / ~4×3.7k |
| **16384** | **UltraFFT v1.0** (100% Ping-Pong) | 737.28 MSPS (4/clk) | **11,273** / **61.16 µs** | 328.0 *(256 data + 72 tw)* | **72** *(post-synth)* | ~8.3k / ~11.4k |
| | UltraFFT Single-Buf *(50% duty, Virtex-7¹)* | 368.64 MSPS | **11,329** / **61.46 µs** | **128.0** *(measured)* | **63** *(3-mul¹)* | 36.3k / 14.7k *(measured¹)* |
| | 4× Xilinx FFT v9.1 (+ Mux Buf, *Vivado²*) | 737.28 MSPS (4/clk) | **49,324** (+4,096) / ~289.82 µs | **313.0** *(4×71 + 29²)* | **72** *(4×18²)* | ~4×3.2k / ~4×5.0k |

**Key Takeaways & Notes:**
1. **Latency Reduction (~75% – 77.1%):** UltraFFT cuts core processing latency by **4.4×** across all classic transform lengths (`11,273` vs. `49,324` cycles at 16384-pt; `2,861` vs. `12,441` cycles at 4096-pt), and avoids the additional $N/4$-cycle frame-serialization delay required to feed 4 serial Xilinx cores.
2. **DSP48 Parity (and Further Savings):** Stage $M-1$ has constant unity twiddle ($W_N^0 = 1$), so synthesis constant-folds its multipliers away leaving $12(M-1)$ DSP48s (36 / 48 / 60 / 72 for 256 / 1024 / 4096 / 16384 points) — identical to 4× Xilinx FFT IP (`4 × 3(M-1)`). Switching to 3-multiplier Gauss complex multiplication reduces DSPs by an additional **25%** (`54` DSP48 at 16384-pt).
3. **BRAM Trade-Off:** At `N = 1024` and `4096`, UltraFFT uses **15%–30% less BRAM36** than 4× Xilinx FFT IP even in full 100% duty-cycle ping-pong mode. At `N = 16384`, 100% ping-pong UltraFFT uses comparable BRAM (`328` vs. `313` BRAM36, reducible below `300` by mapping small-stage twiddle ROMs to LUTs), while the single-buffer 50% duty-cycle architecture (`¹`) measured on Virtex-7 (`xc7vx690t-ffg1927`) requires only **128 BRAM36** (**59% less BRAM**).
4. **Data Provenance:** Values marked `²` (16384-pt Xilinx IP: 71 BRAM36, 18 DSP48, 49,324 cycles; 4096-pt: 12,441 cycles; plus 29 BRAM36 128-bit ping-pong frame mux) are measured directly from Vivado on `xc7vx690t-ffg1927`; smaller-point Xilinx BRAM/LUT figures (`~`) are analytical scaling estimates from PG109 Pipelined Streaming I/O guidelines.

---

## 7. Verification & Quantization Accuracy

### 7.1 Standard Compile, Run & Regression Flow

See [docs/verification/testplan.md](verification/testplan.md) for the complete 36-test matrix and [verification/regression/regression_list.json](../verification/regression/regression_list.json) for suite definitions.

From `verification/` (supports `SIM=verilator` default and `SIM=questa`, plus optional `TRACE=1`):

```bash
cd verification
make lint                                       # Verilator -Wall zero-warning lint
make compile SIM=verilator                      # Compile RTL + tb_harness (or SIM=questa)
make list                                       # List all 36 testcases and 8 suites
make run TC=F-SIG-09                            # Run testcase by ID (or cocotb function name)
make run TC=F-SIG-09 SIM=questa TRACE=1         # Run in Questa and record .wlf waveform
make regress SUITE=smoke                        # Run suite (smoke / unit / functional / arithmetic / timing / param_matrix / p0 / full)
make wave SIM=questa                            # Print waveform viewer command
make clean                                      # Remove build outputs and logs
```

### 7.2 Measured Quantization Benchmarks (`FFT_POINT=16384, DATA_WIDTH=16, TW_WIDTH=16, CONVERGENT, SCALE=[1]*7`)

| Stimulus | RTL vs Fixed-Point RM | RTL vs Float Max Error | NMSE / SQNR | Reference |
| :--- | :---: | :---: | :---: | :--- |
| Complex Gaussian $\mathcal{N}(0,1)+j\mathcal{N}(0,1)$ (32,768 pts) | **0 LSB** (bit-exact) | Re 3.48 / Im 3.96 LSB ($< 4$ LSB) | **-73.557 dB** | Xilinx FFT IP v9.1: -73.761 dB ($\le 4$ LSB) |
| OFDM Frame 0 (QPSK, 3072 SC, peak=1.0) | **0 LSB** (bit-exact) | 3.48 LSB | **-61.42 dB** | 0 overflow (verified in Verilator & Questa) |
| OFDM Frame 1 (16QAM, 1200 SC, peak=1.0, back-to-back) | **0 LSB** (bit-exact) | 3.78 LSB | **-62.13 dB** | 0 overflow, exact 4096-cycle spacing |

### 7.3 Waveform Viewing (Questa / Surfer)

- **Questa (`.wlf`)** with preconfigured Analog spectrum layout:
  ```bash
  vsim -view <path/to/wave.wlf> -do verification/wave.do &
  ```
- **Surfer (`.fst`)**:
  ```bash
  surfer verification/sim_build/wave.fst &
  ```
  Set real/imaginary signals to **Signed + Analog** and magnitude signals to **Unsigned + Analog** with increased row height.

---

## 8. References

1. Xie Y K, Fu B. *Design and implementation of high throughput FFT processor*. Journal of Computer Research and Development, 2004, 41(6): 1022–1029.
2. AMD/Xilinx. *LogiCORE IP Fast Fourier Transform v9.1 Product Guide (PG109)* & *Vivado Design Suite System Generator Reference Guide (UG958)*.
