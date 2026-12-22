# UltraFFT v1.0 — IP 参考手册

[English](UltraFFT_IP_Guide.md) | 简体中文

**作者：** Devin & Gemini

> **4 路并行基 4 流水线快速傅里叶变换 IP 核**
>
> 参考 AMD/Xilinx *Fast Fourier Transform v9.1*（UG958 / PG109）文档规范编写（v1.0 精简版）。

---

## 1. 概述（Overview）

**UltraFFT** 是一个面向高速实时数字信号处理（如宽带频谱检测、5G-NR / LTE OFDM 调制解调、雷达与卫星通信）的开源、参数化 **4 路并行基 4 流水线 FFT IP 核**。

与传统串行 FFT IP（每时钟周期吞吐 1 个采样点）不同，UltraFFT 基于无冲突 4-Bank 存取与重叠乒乓流水线架构，每个时钟周期并行输入并输出 **4 个复数采样点**，在同等工作时钟下实现 **4 倍采样吞吐率**，并显著降低处理延迟。

### 核心特性

- **4 路全并行流式吞吐**：每时钟周期处理 4 个复数采样点（如工作在 184.32 MHz 时，等效采样率达 **737.28 MSPS**），支持 **100% 占空比背靠背连续帧输入**（无帧间空闲拍）。
- **参数化代码生成**：通过 Python 生成器（`rtl/rtl_generator/top.py`）支持配置：
  - 变换点数 $N = 4^m$（$m \ge 2$，即 `16`、`64`、`256`、`1024`、`4096`、`16384` 等）
  - 数据位宽 `DATA_WIDTH`（`4 ~ 32 bit`，默认 16 bit）
  - 旋转因子位宽 `TW_WIDTH`（`4 ~ 32 bit`，默认 16 bit，格式 `Q2.(TW_WIDTH-2)`）
  - 舍入模式 `ROUND_MODE`：`CONVERGENT`（向偶数收敛舍入，默认）/ `HALF_UP` / `TRUNCATE`
  - 可选码位倒序输出 `ENABLE_BIT_REV`（自然序 / 四进制倒序）
- **逐级动态缩放控制**：每级独立 2-bit 缩放因子（`0` / `1` / `2` / `3` bit 右移），避免内部溢出，并提供逐级溢出标志 `sts_ovflo_stg`。
- **Bit-Accurate 定点仿真模型**：提供与 RTL 逐 bit 精确一致（**0 LSB 误差**）的 Python 定点参考模型（[model/ultra_fft.py](../model/ultra_fft.py)）。
- **厂商无关、综合友好**：纯标准 SystemVerilog 实现，无 Xilinx/Intel 专属原语；同步复位、BRAM 友好型乒乓存储与 1/4 象限对称旋转因子 ROM，可直接用于 FPGA 综合、Verilator 或 Questa 仿真。

---

## 2. 原理与架构（Theory of Operation & Architecture）

### 2.1 数学定义

UltraFFT 计算 $N$ 点正向离散傅里叶变换（DFT）：

$$
X[k] = \frac{1}{S} \sum_{n=0}^{N-1} x[n]\, W_N^{nk}, \quad W_N = e^{-j\frac{2\pi}{N}}, \quad k = 0, 1, \dots, N-1
$$

其中总缩放因子 $S = 2^{\sum_{s=0}^{M-1} \text{scale}_s}$，$M = \log_4(N)$ 为基 4 运算级数。

### 2.2 流水线架构

UltraFFT 采用 **基 4 频域抽取（Radix-4 DIF）** 流水线结构，由 $M = \log_4(N)$ 级运算单元（`ultra_fft_stage`）级联 1 级可选的四进制码位倒序单元（`ultra_fft_bit_rev`）组成：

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

各级内部机制：
1. **无冲突 4-Bank 换向器（`ultra_fft_commutator`）**：按 Xie & Fu 模 4 循环移位映射将 4 路并行数据写入 4 块简单双端口 RAM，保证任意级读写 4 个蝶形操作数均无 Bank 冲突；采用**重叠存取**（写至阈值 `RD_SIGN` 即启动读出）与**乒乓双缓冲**（每帧自动翻转 Buffer 页），在最小化延迟的同时实现 100% 连续背靠背流式吞吐。
2. **1/4 象限对称旋转因子 ROM（`ultra_fft_tw_rom`）**：仅存储第一象限 $N/4$ 个采样点，通过 2 拍同步查表与象限符号/实虚交换重构完整 $W_N^k$；最后一级（`STAGE = M - 1`）旋转因子恒为 $1$，自动旁路 ROM。
3. **基 4 蝶形单元（`ultra_fft_btf`）**：3 拍全同步流水线（基 4 加减矩阵 → 复数乘法与第 1 路对齐延迟 → 寄存式舍入与饱和）。
4. **四进制码位倒序（`ultra_fft_bit_rev`）**：与换向器同构的 4-Bank 乒乓重排模块，将最后一级输出的四进制倒序重排为自然频点顺序 $X[0], X[1], \dots, X[N-1]$。

---

## 3. 端口说明（Port Descriptions）

顶层模块：`ultra_fft_top`（[rtl/ultra_fft_top.sv](../rtl/ultra_fft_top.sv)）。

| 端口名 | 方向 | 位宽 | 极性 / 说明 |
| :--- | :---: | :---: | :--- |
| `clk` | Input | 1 | 系统时钟，上升沿有效 |
| `rst` | Input | 1 | 同步复位，高电平有效（建议至少维持 2 个时钟周期） |
| `din` | Input | `DATA_WIDTH * 2 * 4` | 4 路并行复数输入数据总线（打包格式见 3.1 节） |
| `din_vld` | Input | 1 | 输入数据有效标志，高电平有效（单帧内需连续 $N/4$ 拍有效） |
| `din_start` | Input | 1 | 帧起始脉冲，在每帧第 1 拍（$n=0,1,2,3$）拉高 1 拍；连续帧亦可置 0 自动循环 |
| `cfg_scale` | Input | `2 * NUM_STAGES` | 逐级缩放配置向量，第 $s$ 级对应 `cfg_scale[2*s +: 2]` |
| `dout` | Output | `DATA_WIDTH * 2 * 4` | 4 路并行复数输出数据总线（格式与 `din` 相同） |
| `dout_vld` | Output | 1 | 输出数据有效标志，高电平有效（每帧连续输出 $N/4$ 拍） |
| `dout_start` | Output | 1 | 输出帧起始脉冲，与每帧第 1 拍有效输出（$k=0,1,2,3$）同拍拉高 |
| `sts_ovflo_stg` | Output | `NUM_STAGES` | 逐级瞬时溢出标志，`sts_ovflo_stg[s]=1` 表示第 $s$ 级当拍发生饱和 |
| `sts_ovflo` | Output | 1 | 全局溢出标志（`\|sts_ovflo_stg`） |

### 3.1 总线打包格式（以 `DATA_WIDTH = 16` 为例，共 128 bit）

每个时钟周期 `t`（$t = 0, 1, \dots, N/4 - 1$）传输 4 个连续采样点 $x[4t] \sim x[4t+3]$（输出自然序下为 $X[4t] \sim X[4t+3]$），每路复数采用 **高位虚部、低位实部** 的二进制补码打包：

| 位段（`DATA_WIDTH = W`） | 16-bit 示例位段 | 含义 |
| :--- | :--- | :--- |
| `[W-1 : 0]` | `[15:0]` | Lane 0 实部 `Re(x[4t + 0])`（signed） |
| `[2W-1 : W]` | `[31:16]` | Lane 0 虚部 `Im(x[4t + 0])`（signed） |
| `[3W-1 : 2W]` | `[47:32]` | Lane 1 实部 `Re(x[4t + 1])`（signed） |
| `[4W-1 : 3W]` | `[63:48]` | Lane 1 虚部 `Im(x[4t + 1])`（signed） |
| `[5W-1 : 4W]` | `[79:64]` | Lane 2 实部 `Re(x[4t + 2])`（signed） |
| `[6W-1 : 5W]` | `[95:80]` | Lane 2 虚部 `Im(x[4t + 2])`（signed） |
| `[7W-1 : 6W]` | `[111:96]` | Lane 3 实部 `Re(x[4t + 3])`（signed） |
| `[8W-1 : 7W]` | `[127:112]` | Lane 3 虚部 `Im(x[4t + 3])`（signed） |

---

## 4. 参数配置与缩放调度（Configuration & Scaling Schedule）

### 4.1 IP 可视化配置工具与 RTL 参数

可通过 Vivado 风格可视化工具 [tools/ultra_fft_gui.py](../tools/ultra_fft_gui.py)（左侧实时预览 IP Symbol、延迟、资源估算与端口表，右侧配置参数并一键生成）或 CLI [rtl/rtl_generator/top.py](../rtl/rtl_generator/top.py) 生成指定配置的 RTL：

```bash
python3 tools/ultra_fft_gui.py
```

| 生成器 CLI 参数 | RTL 参数 | 可选范围 | 默认值 | 说明 |
| :--- | :--- | :--- | :---: | :--- |
| `--fft-point` | `FFT_POINT` | $4^m$（$m \ge 2$） | `16384` | FFT 变换点数（如 16, 64, 256, 1024, 4096, 16384） |
| `--data-width` | `DATA_WIDTH` | `4 ~ 32` | `16` | 输入/输出单路实部或虚部的有符号位宽 |
| `--tw-width` | `TW_WIDTH` | `4 ~ 32` | `16` | 旋转因子实部/虚部位宽（格式 `Q2.(TW_WIDTH-2)`） |
| `--round-mode` | *(生成期固化)* | `CONVERGENT` / `HALF_UP` / `TRUNCATE` | `CONVERGENT` | 蝶形输出舍入策略 |
| `--no-bit-rev` | `ENABLE_BIT_REV` | `1'b1` / `1'b0` | `1'b1` | `1`：自然序输出；`0`：旁路码位倒序模块（节省延迟与 BRAM） |
| `--out-dir` | — | 任意目录 | `rtl/` | 生成的 SystemVerilog 文件输出路径 |

```bash
# 生成默认 16384 点、16-bit 数据/旋转因子、收敛舍入、自然序输出 IP
python3 rtl/rtl_generator/top.py

# 生成 4096 点、16-bit 数据、18-bit 旋转因子、关闭码位倒序的自定义 IP
python3 rtl/rtl_generator/top.py --fft-point 4096 --data-width 16 --tw-width 18 --no-bit-rev --out-dir rtl_4096
```

### 4.2 缩放调度向量 `cfg_scale`（对标 Xilinx `SCALE_SCH`）

`cfg_scale` 总位宽为 `2 * NUM_STAGES`，每 2 bit 控制对应一级蝶形输出的右移位数：
- `2'b00`：不缩放（$\div 1$）
- `2'b01`：右移 1 bit（$\div 2$）
- `2'b10`：右移 2 bit（$\div 4$，可完全保证基 4 蝶形不发生累加溢出）
- `2'b11`：右移 3 bit（$\div 8$）

| 场景 | `cfg_scale`（高→低：Stage 6..0） | 总缩放倍数 | 适用信号 |
| :--- | :--- | :---: | :--- |
| **酉变换 / 5G-NR OFDM** | `14'b01_01_01_01_01_01_01` (`14'h1555`) | $1/2^7 = 1/\sqrt{N}$ | 高斯噪声、OFDM 通信信号（推荐） |
| **防溢出保守缩放** | `14'b10_10_10_10_10_10_10` (`14'h2AAA`) | $1/2^{14} = 1/N$ | 强直流、单音满幅度信号（零溢出保证） |
| **无缩放** | `14'b00_00_00_00_00_00_00` (`14'h0000`) | $1$ | 冲激响应测试或极小幅度输入 |

---

## 5. 定点运算与精确仿真模型（Fixed-Point & Bit-Accurate Model）

### 5.1 定点数据格式与内部位宽增长

1. **输入/输出数据格式**：由用户自定义小数位 `FRAC_LEN`（典型 `DATA_WIDTH = 16, FRAC_LEN = 12`，即 `fix16_12`，表示范围 $[-8.0,\; +8.0 - 2^{-12}]$）。硬件运算直接对有符号补码移位舍入，任意 `Q(W-F).F` 均直接兼容。
2. **旋转因子格式**：采用 **`Q2.(TW_WIDTH-2)`**（16 bit 时为 `fix16_14`，比例因子 $2^{14} = 16384$）：
   - $+1.0$ 精确表示为 `+16384`（`16'h4000`），$-1.0$ 精确表示为 `-16384`（`16'hC000`），不存在 `Q1.15` 中 $+1.0$ 截断为 `32767` 的增益失配与取反溢出问题。
3. **蝶形内部全精度位宽**：
   - 加减矩阵输出：`SUM_WIDTH = DATA_WIDTH + 2`（16 bit 输入时为 18 bit，无溢出）
   - 复数乘法输出：`PROD_WIDTH = SUM_WIDTH + TW_WIDTH + 1`（35 bit，无溢出）
   - 舍入右移位数：Lane 0 为 `scale`，Lane 1/2/3 为 `(TW_WIDTH - 2) + scale`。
4. **舍入与饱和策略**：支持 `CONVERGENT`（向偶数收敛舍入，默认，与 IEEE-754 / Xilinx FFT IP v9.1 一致）、`HALF_UP`、`TRUNCATE`；超出 $[-2^{W-1},\; 2^{W-1}-1]$ 时对称饱和钳位并置位 `sts_ovflo_stg[s]`。

### 5.2 Bit-Accurate 定点仿真模型（[model/ultra_fft.py](../model/ultra_fft.py)）

[model/ultra_fft.py](../model/ultra_fft.py) 提供与 UltraFFT RTL **0 LSB 逐 bit 一致**的向量化 Python 参考模型（`fixed_point=True`），同时支持浮点模式（`fixed_point=False`）。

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
scale_sch = [1] * cfg.num_stages  # 每级 ÷2，总 ÷128

rng = np.random.default_rng(0)
x = rng.standard_normal(cfg.fft_point) + 1j * rng.standard_normal(cfg.fft_point)
re_i, im_i = float_to_fixed_int(x, cfg)
x_q = (re_i + 1j * im_i) / cfg.scale

# 运行 Bit-Accurate 定点模型（与 RTL 0 LSB 一致）
y_fix = ultra_fft_1d(x_q, cfg, apply_rev=True, fixed_point=True, scale_sch=scale_sch)

# 与双精度浮点 FFT 比对误差
y_ref = np.fft.fft(x_q) / (1 << sum(scale_sch))
err_lsb = np.abs(y_fix - y_ref) * cfg.scale
nmse_db = 10 * np.log10(np.mean(np.abs(y_fix - y_ref)**2) / np.mean(np.abs(y_ref)**2))
print(f"Max error: {np.max(err_lsb):.2f} LSB, NMSE: {nmse_db:.3f} dB")
```

---

## 6. 时序、延迟与吞吐率（Timing, Latency & Throughput）

### 6.1 帧接口时序规范

- **单帧长度**：每帧输入持续 $N/4$ 个时钟周期（`din_vld = 1`），首拍置 `din_start = 1`。
- **背靠背连续流**：上一帧结束后下一拍可直接输入新帧，输出 `dout_vld` 保持连续，每间隔 $N/4$ 拍产生一个 `dout_start` 脉冲。
- **帧间有间隙**：允许任意拍 `din_vld = 0`。

### 6.2 精确处理延迟（`din_start` 采样沿 → `dout_start` 输出沿）

- 关闭码位倒序（`ENABLE_BIT_REV = 0`）：$L_{\text{no\_rev}} = 1 + \sum_{s=0}^{M-1}\text{RD\_SIGN}_s + 12(M - 1) + 9 + 1$
- 开启码位倒序（`ENABLE_BIT_REV = 1`）：$L_{\text{rev}} = L_{\text{no\_rev}} + \text{RD\_SIGN}_{\text{rev}} + 6$

| `FFT_POINT` ($N$) | 级数 ($M$) | 单帧拍数 ($N/4$) | 延迟（`ENABLE_BIT_REV=0`） | 延迟（`ENABLE_BIT_REV=1`） | 吞吐率 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 16 | 2 | 4 | 29 cycles | 38 cycles | 4 samples/clk |
| 64 | 3 | 16 | 62 cycles | 80 cycles | 4 samples/clk |
| 256 | 4 | 64 | 158 cycles | 221 cycles | 4 samples/clk |
| 1024 | 5 | 256 | 506 cycles | 749 cycles | 4 samples/clk |
| 4096 | 6 | 1024 | 1,862 cycles | 2,861 cycles | 4 samples/clk |
| **16384** | **7** | **4096** | **7,250 cycles** | **11,273 cycles** | **4 samples/clk** |

> 相比 Xilinx 串行 16384 点 FFT IP v9.1（延迟 49,324 cycles，1 sample/clk），UltraFFT 处理延迟降低 **77.1%**，数据吞吐率提升 **4×**。

### 6.3 与 4× Xilinx LogiCORE FFT v9.1 详细对比

由于单个 Xilinx FFT IP v9.1（*Pipelined, Streaming I/O*）每时钟周期仅处理 **1 个采样点**，要在同等工作时钟下（如 184.32 MHz → 737.28 MSPS）实现与 UltraFFT 相同的 **4 采样点/拍** 连续流吞吐，传统方案必须并行例化 **4 个 Xilinx FFT IP**，并在输入输出端额外配置 128-bit 宽、深度为 $N$ 的乒乓帧级并串/串并转换缓存。

**对比基准：** 16-bit 数据（`fix16_12`）、16-bit 旋转因子、缩放模式、向偶数收敛舍入、自然序输出，器件参考 Xilinx 7-Series（`xc7vx690t-ffg1927`）。

| 变换点数 ($N$) | 实现方案 | 等效吞吐率（@184.32 MHz） | 核心延迟（cycles / µs） | BRAM36K 估算/实测 | DSP48 | LUT / FF（估算） |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| **256** | **UltraFFT v1.0**（100% 乒乓流） | 737.28 MSPS (4/clk) | **221** / **1.20 µs** | 14.5 | **36** | ~4.8k / ~6.6k |
| | 4× Xilinx FFT v9.1（+ 帧缓存） | 737.28 MSPS (4/clk) | ~880 (+64) / ~5.12 µs | ~9 *（4×2 + 1）* | 36 *（4×9）* | ~4×1.4k / ~4×2.2k |
| **1024** | **UltraFFT v1.0**（100% 乒乓流） | 737.28 MSPS (4/clk) | **749** / **4.06 µs** | **18.0** | **48** | ~6.0k / ~8.1k |
| | 4× Xilinx FFT v9.1（+ 帧缓存） | 737.28 MSPS (4/clk) | ~3,170 (+256) / ~18.59 µs | ~26 *（4×6 + 2）* | 48 *（4×12）* | ~4×1.9k / ~4×2.9k |
| **4096** | **UltraFFT v1.0**（100% 乒乓流） | 737.28 MSPS (4/clk) | **2,861** / **15.52 µs** | **71.0** | **60** | ~7.2k / ~9.7k |
| | 4× Xilinx FFT v9.1（+ 帧缓存） | 737.28 MSPS (4/clk) | **12,441** (+1,024) / ~73.05 µs | ~84 *（4×19 + 8）* | 60 *（4×15）* | ~4×2.4k / ~4×3.7k |
| **16384** | **UltraFFT v1.0**（100% 乒乓流） | 737.28 MSPS (4/clk) | **11,273** / **61.16 µs** | 328.0 *（256 数据 + 72 ROM）* | **72** *（综合后）* | ~8.3k / ~11.4k |
| | UltraFFT 单缓冲 *（50% 占空比，Virtex-7¹）* | 368.64 MSPS | **11,329** / **61.46 µs** | **128.0** *（实测）* | **63** *（3 乘¹）* | 36.3k / 14.7k *（实测¹）* |
| | 4× Xilinx FFT v9.1（+ 帧缓存，*Vivado²*） | 737.28 MSPS (4/clk) | **49,324** (+4,096) / ~289.82 µs | **313.0** *（4×71 + 29²）* | **72** *（4×18²）* | ~4×3.2k / ~4×5.0k |

**核心结论与数据口径说明：**
1. **延迟大幅降低（75% ~ 77.1%）**：UltraFFT 在各经典点数下核心处理延迟均比 4× Xilinx FFT IP 低约 **4.4 倍**（16384 点 `11,273` vs `49,324` cycles，4096 点 `2,861` vs `12,441` cycles），且无需 4 路并转串带来的额外 $N/4$ 拍帧级缓存延迟。
2. **DSP48 占用持平（并可进一步压缩）**：UltraFFT 末级（Stage $M-1$）旋转因子恒为 $1+0j$，综合时常数折叠为 0 DSP，实际仅需 $12(M-1)$ 个 DSP48（256 / 1024 / 4096 / 16384 点对应 36 / 48 / 60 / 72），与 4× Xilinx FFT IP（`4 × 3(M-1)`）完全持平；若进一步采用 3 乘法器高斯复数乘，还可再省 **25%** DSP（16384 点降至 54 个）。
3. **BRAM 资源权衡**：在 `1024` 与 `4096` 点下，UltraFFT 即使开启 100% 连续乒乓流，BRAM36 仍比 4× Xilinx FFT IP 少 **15% ~ 30%**；在 `16384` 点下，100% 乒乓模式与 4× Xilinx IP 相当（`328` vs `313`，若小点数级旋转因子改用 LUT 存储可压到 300 以内），而采用单缓冲 50% 占空比方案（`¹`）在 Virtex-7 上实测仅需 **128 块 BRAM36**（节省 **59%**）。
4. **数据来源**：标注 `²` 的 16384 点 Xilinx IP 数据（单核 71 BRAM36、18 DSP48、49,324 拍；4096 点 12,441 拍；外挂 128-bit 乒乓缓存 29 BRAM36）为 Vivado 在 `xc7vx690t-ffg1927` 上的实测值；标注 `~` 的小点数 Xilinx 数据按 PG109 *Pipelined Streaming I/O* 架构规模推算。

---

## 7. 验证与误差基准（Verification & Quantization Accuracy）

### 7.1 标准编译、运行与回归命令

完整测试点表见 [docs/verification/testplan.zh-CN.md](verification/testplan.zh-CN.md)，回归列表见 [verification/regression/regression_list.json](../verification/regression/regression_list.json)。

```bash
cd verification
make lint                                       # Verilator -Wall 零告警静态检查
make compile SIM=verilator                      # 编译 RTL + tb_harness（或 SIM=questa）
make list                                       # 列出全部 36 项 Testcase 与 8 个回归集
make run TC=F-SIG-09                            # 手动指定 Testcase ID（或 cocotb 函数名）运行
make run TC=F-SIG-09 SIM=questa TRACE=1         # 使用 Questa 运行并记录 .wlf 波形
make regress SUITE=smoke                        # 运行回归集（smoke / unit / functional / arithmetic / timing / param_matrix / p0 / full）
make wave SIM=questa                            # 查看波形打开命令（Questa .wlf / Surfer .fst）
make clean                                      # 清理编译产物与日志
```

### 7.2 实测精度基准（`FFT_POINT = 16384, DATA_WIDTH = 16, TW_WIDTH = 16, CONVERGENT, SCALE = [1]*7`）

| 测试激励 | RTL vs 定点模型 | RTL vs 浮点 FFT 最大误差 | NMSE / SQNR | 对比参考 |
| :--- | :---: | :---: | :---: | :--- |
| 复高斯白噪声 $\mathcal{N}(0,1)+j\mathcal{N}(0,1)$（32768 点） | **0 LSB**（逐 bit 一致） | 实部 3.48 / 虚部 3.96 LSB（$< 4$ LSB） | **-73.557 dB** | Xilinx FFT IP v9.1：-73.761 dB（$\le 4$ LSB） |
| OFDM Frame 0（QPSK, 3072 SC, peak=1.0） | **0 LSB**（逐 bit 一致） | 3.48 LSB | **-61.42 dB** | 零溢出（Verilator & Questa 均通过） |
| OFDM Frame 1（16QAM, 1200 SC, peak=1.0, 背靠背） | **0 LSB**（逐 bit 一致） | 3.78 LSB | **-62.13 dB** | 零溢出，帧间隔精确 4096 拍 |

### 7.3 波形查看（Questa / Surfer）

- **Questa（`.wlf`）**：
  ```bash
  vsim -view <path/to/wave.wlf> -do verification/wave.do &
  ```
- **Surfer（`.fst`）**：
  ```bash
  surfer verification/sim_build/wave.fst &
  ```
  将实/虚部信号设为 **Signed + Analog**，幅度信号设为 **Unsigned + Analog** 并调大行高。

---

## 8. 参考文献（References）

1. Xie Y K, Fu B. *Design and implementation of high throughput FFT processor*. Journal of Computer Research and Development, 2004, 41(6): 1022–1029.
2. AMD/Xilinx. *LogiCORE IP Fast Fourier Transform v9.1 Product Guide (PG109)* & *Vivado Design Suite System Generator Reference Guide (UG958)*.
