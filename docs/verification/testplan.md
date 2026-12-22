# UltraFFT v1.0 — Verification Testplan

English | [简体中文](testplan.zh-CN.md)

**Authors:** Devin & Gemini

> **Pass Criteria:**
> - **Hard Bit-Exact Reference (RM):** All functional, arithmetic, timing, and parameter-matrix tests compare DUT output against the bit-accurate fixed-point model [model/ultra_fft.py](../../model/ultra_fft.py) (`fixed_point=True`) with strict **0 LSB** tolerance.
> - **Algorithmic Float Reference:** Simultaneously cross-checks against double-precision `numpy.fft.fft / 2^Σscale` for max LSB error and NMSE / SQNR.
> - **Protocol & Status Checks:** Verifies exact cycle latency, `dout_start` alignment, `dout_vld` continuity, and exact `sts_ovflo_stg` / `sts_ovflo` assertion.

---

## 1. Dimension 1 — Sub-Module Unit Tests (`tests/test_unit_blocks.py`)

| ID | Priority | Suites | DUT Module | Test Objective | Stimulus | Expected Result & RM Check |
| :--- | :---: | :---: | :--- | :--- | :--- | :--- |
| `U-TW-01` | P1 | `unit` | `ultra_fft_tw_rom` | Full-address & 4-quadrant reconstruction | Sweep `full_addr = 0 .. N-1`, covering $Q_0..Q_3$, cardinal points $0, N/4, N/2, 3N/4$, and neighbors $N/4\pm 1$ | Exact 2-cycle latency; cardinal points equal $\pm 2^{TW-2}$; **0 LSB** match vs `TwiddleROM.lookup_vec(fixed_point=True)` |
| `U-BTF-01` | P1 | `unit` | `ultra_fft_btf` | Radix-4 butterfly matrix & rotation | Identity matrix $0.25\mathbf{I}_4$ + 200 random complex vectors + multi-quadrant twiddles | Exact 3-cycle latency; `ov_dout1..4`, `o_vld`, `o_start`, `o_ovflo` aligned; **0 LSB** vs RM |
| `U-BTF-02` | P1 | `unit` | `ultra_fft_btf` | Convergent `.5` tie-breaking | Exact positive/negative half-integers ($\pm 0.5, \pm 1.5, \pm 2.5, \pm 3.5$ LSB) across `scale = 1..3` | Unbiased round-to-even under `CONVERGENT`; **0 LSB** vs RM |
| `U-BTF-03` | P1 | `unit` | `ultra_fft_btf` | Independent 8-channel +/- saturation | Per-lane Re/Im directed +/- saturation + `-32768` extremes | Saturated channel clamps to `MAX_POS`/`MIN_NEG` with zero cross-channel pollution; `o_ovflo=1`; **0 LSB** vs RM |
| `U-COM-01` | P1 | `unit` | `ultra_fft_commutator` | Conflict-free address mapping & ping-pong | Unique index-encoded `x[n]` streamed for 3 back-to-back frames (`STAGE=1`) | **0 LSB** vs `_commute_array`; `rd_cnt`/`rd_vld`/`rd_start`/`rd_data_flat` cycle-aligned |
| `U-REV-01` | P1 | `unit` | `ultra_fft_bit_rev` | Radix-4 digit reversal & latency margin | Unique index `x[k] = k` streamed for 3 back-to-back frames | Exact digit reversal; latency `RD_SIGN_REV + 6`; zero cross-frame leakage; **0 LSB** vs `fft_rev` RM |

---

## 2. Dimension 2 — Mathematical & Signal Tests (`tests/test_top_functional.py`)

| ID | Priority | Suites | Test Objective | Stimulus | Expected Result & RM Check |
| :--- | :---: | :---: | :--- | :--- | :--- |
| `F-SIG-01` | P0 | `smoke`, `functional` | All-zero input (zero bias) | All-zero frame with `scale=[0]*M` and `[1]*M` | Output strictly 0 (`max = 0 LSB`), `sts_ovflo = 0`, **0 LSB** vs RM |
| `F-SIG-02` | P0 | `smoke`, `functional` | Unit impulse ($n=0$ & cross-lane offsets) | $x[n_0]=1.0$ for $n_0 \in \{0, 1, 2, 3, 4, N/4-1, N/2, N-1\}$, `scale=[0]*M` | Flat $1+j0$ at $n_0=0$; exact linear phase for $n_0>0$; **0 LSB** vs RM |
| `F-SIG-03` | P0 | `functional` | DC & Nyquist tones | $x[n]=A$ and $x[n]=A(-1)^n$ ($A \in \{+1,-1,+7.5,-8.0\}$), `scale=[2]*M` | Energy concentrated at $k=0$ or $k=N/2$, 0 overflow, **0 LSB** vs RM |
| `F-SIG-04` | P0 | `smoke`, `functional` | Single complex exponentials | $A e^{j2\pi k_0 n/N}$ for $k_0 \in \{1, 2, 3, 7, N/4, N/2-1, 3N/4, N-1\}$, `scale=[2]*M` | Single peak at $k_0$, SFDR $> 70\text{ dB}$, **0 LSB** vs RM |
| `F-SIG-05` | P1 | `functional` | Non-integer bin tone (spectral leakage) | $A e^{j2\pi (k_0 + 0.37) n/N}$, `scale=[1]*M` | Dirichlet sinc leakage within 4.5 LSB of float; **0 LSB** vs RM |
| `F-SIG-06` | P1 | `functional` | Linearity & real-input Hermitian symmetry | Superposition $0.5(x_1+x_2)$ and real random input $x[n]\in\mathbb{R}$ | Linearity & $X[N-k] \approx X^*[k]$ satisfied; **0 LSB** vs RM |
| `F-SIG-07` | P1 | `functional` | Linear FM Chirp | Full-band complex chirp $A e^{j\pi n^2/N}$, `scale=[1]*M` | Flat broadband spectrum exercising all twiddles; **0 LSB** vs RM |
| `F-SIG-08` | P0 | `functional` | Complex Gaussian NMSE benchmark (16384-pt) | 2-frame $r,i\sim\mathcal{N}(0,1)$ (`fix16_12`), `scale=[1]*7` | **0 LSB** vs RM; float max $< 4$ LSB; NMSE $\le -72.0\text{ dB}$ (~`-73.56 dB`) |
| `F-SIG-09` | P0 | `smoke`, `functional` | Wideband OFDM (QPSK + 16QAM, 16384-pt) | Back-to-back QPSK (3072 SC) + 16QAM (1200 SC) OFDM frames, `scale=[1]*7` | **0 LSB** vs RM; SQNR $> 55\text{ dB}$ (~`61-62 dB`); 0 overflow |
| `F-SIG-10` | P1 | `functional` | Two-tone dynamic range (-60 dB weak tone) | Strong tone $A_1=1.5$ + weak tone $A_2=2^{-9}$, `scale=[1]*M` | Weak tone clearly detected (SNR $> 15\text{ dB}$ over median floor); **0 LSB** vs RM |

---

## 3. Dimension 3 — Fixed-Point Arithmetic, Scaling & Overflow (`tests/test_top_arithmetic.py`)

| ID | Priority | Suites | Test Objective | Stimulus | Expected Result & RM Check |
| :--- | :---: | :---: | :--- | :--- | :--- |
| `A-SCL-01` | P0 | `arithmetic` | Asymmetric per-stage `cfg_scale` routing | 4 asymmetric schedules (`[2,0,..]`, `[0,..,2]`, `[0,1,2,..]`, `[3,1,0,..]`) | Each matches RM **0 LSB** and exact overflow mask |
| `A-SCL-02` | P0 | `arithmetic` | Full-scale extremes (`0x8000` / `0x7FFF`) | All `MIN_NEG`, all `MAX_POS`, and alternating extremes under `scale=[2]*M` & `[1]*M` | Zero wrap-around under `[2]*M`; clean saturation under `[1]*M`; **0 LSB** vs RM |
| `A-OVF-01` | P0 | `arithmetic` | Directed per-stage overflow & `sts_ovflo_stg` | Amplitude-swept DC causing first overflow at each stage $s = 0..M-1$ | `sts_ovflo_stg[s]=1`, earlier stages `0`, `sts_ovflo=1`; **0 LSB** vs RM |
| `A-RND-01` | P1 | `arithmetic` | Rounding mean-bias statistics | 4-frame Gaussian noise measuring mean error across `ROUND_MODE` | **0 LSB** vs RM; `CONVERGENT` mean bias $< 0.15$ LSB |

---

## 4. Dimension 4 — Timing, Control, Reset & Ping-Pong (`tests/test_top_timing.py`)

| ID | Priority | Suites | Test Objective | Stimulus | Expected Result & RM Check |
| :--- | :---: | :---: | :--- | :--- | :--- |
| `T-STR-01` | P0 | `smoke`, `timing` | Single-frame exact latency & idle tails | 5 idle cycles → 1 random frame → idle drain | Exact latency $L_{\text{rev}}$ / $L_{\text{no\_rev}}$; `dout_vld` continuous $N/4$ cycles; clean idle zeros; **0 LSB** vs RM |
| `T-STR-02` | P0 | `smoke`, `timing` | 5 heterogeneous frames back-to-back | Zero-gap 5 frames (impulse / tone / QPSK / 16QAM / Gaussian) | Continuous $5N/4$-cycle `dout_vld`; 5 `dout_start` spaced by $N/4$; all 5 **0 LSB** vs RM |
| `T-STR-03` | P0 | `timing` | `din_start = 1` vs `0` auto-wrap | 3 continuous frames with `din_start = [1, 0, 1]` | All 3 frames **0 LSB** vs RM with zero 1-cycle drift |
| `T-STR-04` | P0 | `timing` | Variable inter-frame idle gaps | 5 frames separated by `1, 2, 3, N/8, N+32` idle cycles | Constant exact latency per frame; all 5 **0 LSB** vs RM |
| `T-RST-01` | P0 | `timing` | Mid-operation reset & clean recovery | Assert `rst` for 3 cycles during write / pipeline / bit-rev, then send clean frame | Immediate output clearing on `rst`; post-reset frame **0 LSB** vs RM |
| `T-CFG-01` | P1 | `timing` | Dynamic `cfg_scale` switch after drain | Frame 0 with `[1]*M` → drain → switch to `[2]*M` for Frame 1 | Both frames **0 LSB** vs RM under respective scales |
| `T-BUB-01` | P1 | `timing` | Early intra-frame `din_vld=0` bubbles | Insert `din_vld=0` bubbles strictly before Stage-0 `RD_SIGN` | Write pipeline absorbs early bubbles cleanly; **0 LSB** vs RM |

---

## 5. Dimension 5 — IP Generator Parameter Matrix (`regression_list.json`)

| ID | Priority | `FFT_POINT` | `DATA_W` | `TW_W` | `ROUND_MODE` | `ENABLE_BIT_REV` | Focus |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `P-MAT-01` | P0 | 16 | 16 | 16 | `CONVERGENT` | `True` | Min size (`CNT_WIDTH=2`, `gen_wr_min`/`num_pairs=1`) |
| `P-MAT-02` | P0 | 64 | 16 | 16 | `CONVERGENT` | `True` | 3-stage middle-stage coverage (`gen_wr_mid`) |
| `P-MAT-03` | P0 | 256 | 12 | 14 | `HALF_UP` | `True` | Narrow asymmetric widths + `HALF_UP` |
| `P-MAT-04` | P0 | 1024 | 18 | 18 | `TRUNCATE` | `False` | Digit-reversal bypassed (`apply_rev=False`) + 18-bit + `TRUNCATE` |
| `P-MAT-05` | P0 | 4096 | 16 | 16 | `CONVERGENT` | `True` | Classic 6-stage 4096-point configuration |
| `P-MAT-06` | P0 | 16384 | 16 | 16 | `CONVERGENT` | `True` | Default full-scale 7-stage configuration |
| `P-MAT-07` | P1 | 256 | 24 | 24 | `CONVERGENT` | `True` | High-precision 24-bit datapath (`PROD_WIDTH=51`) |
| `P-NEG-01` | P1 | Invalid | — | — | — | — | Negative CLI validation in `rtl/rtl_generator/top.py` |

---

## 6. Dimension 6 — Code Quality & FPGA Sign-off

| ID | Priority | Check | Method | Expected Result |
| :--- | :---: | :--- | :--- | :--- |
| `Q-LNT-01` | P0 | Multi-config static lint | `verilator --lint-only -Wall` across `P-MAT-01..07` | 0 Errors, 0 Warnings |
| `Q-SYN-01` | P2 | Vivado synthesis & resource inference | `synth_design` BRAM / DSP48 audit | 4-bank RAM & ROM infer BRAM; butterfly multiplies map to DSP48 |
| `Q-STA-01` | P2 | Vivado static timing analysis | Constrain target clock (184.32 / 200 MHz) | WNS $\ge 0$, WHS $\ge 0$ |
