# UltraFFT

[English](README.md) | 简体中文

**作者：** Devin & Gemini

**UltraFFT** 是一个开源、参数化的 **4 路并行基 4 流水线 FFT IP 核**（SystemVerilog），基于无冲突 4-Bank 重叠乒乓存取架构，支持每时钟周期 4 个复数采样点的 100% 连续背靠背流式吞吐，并配套与 RTL 逐 bit 精确一致（0 LSB）的 Python 定点仿真模型与可重复 Cocotb 回归验证体系。

- **IP 参考手册（Xilinx IP 风格）：** [docs/UltraFFT_IP_Guide.zh-CN.md](docs/UltraFFT_IP_Guide.zh-CN.md)（[English](docs/UltraFFT_IP_Guide.md)）
- **完整测试点分解表（6 维度 36 项）：** [docs/verification/testplan.zh-CN.md](docs/verification/testplan.zh-CN.md)（[English](docs/verification/testplan.md) | [CSV](docs/verification/testplan.csv)）

---

## 特性一览

- **4 路全并行流式处理**：每拍吞吐 4 个复数点，支持无间隙背靠背连续帧输入（例如 184.32 MHz 时钟下等效采样率 **737.28 MSPS**）。
- **参数化 RTL 生成**：支持任意 $N = 4^m$（$m \ge 2$，如 `16`、`64`、`256`、`1024`、`4096`、`16384`）、可配置数据位宽、旋转因子位宽（`Q2.(TW_WIDTH-2)`）、舍入模式（`CONVERGENT` / `HALF_UP` / `TRUNCATE`）以及可选四进制码位倒序输出（`ENABLE_BIT_REV`）。
- **低延迟与高精度**：16384 点自然序延迟仅 **11,273 cycles**（相比串行 FFT IP 降低 77%），复高斯测试 NMSE 达 **-73.56 dB**（$< 4$ LSB，与 Xilinx FFT IP v9.1 相当）。
- **Bit-Accurate 定点模型**：[model/ultra_fft.py](model/ultra_fft.py) 与 RTL 仿真结果 0 LSB 逐 bit 一致。
- **多仿真器统一验证**：`verification/Makefile` 统一支持 **Verilator** 与 **Questa（ModelSim）**，提供完整 Cocotb 用例与可重复回归集。

---

## 与 4× Xilinx LogiCORE FFT v9.1 关键参数对比

单个 Xilinx FFT IP v9.1（*Pipelined, Streaming I/O*）每时钟周期仅处理 **1 个采样点**。在同等工作时钟下要达到 UltraFFT 的 **4 采样点/拍** 连续吞吐，传统方案需例化 **4 个 Xilinx FFT IP** 并外挂 4 进 1 出 / 1 进 4 出乒乓帧级缓存。

*（对比基准：16-bit 数据 `fix16_12`、16-bit 旋转因子、缩放收敛舍入、自然序输出、184.32 MHz 时钟 → 737.28 MSPS）*

| FFT 点数 ($N$) | 关键指标 | **UltraFFT v1.0**（100% 乒乓流） | **4× Xilinx FFT v9.1**（含帧缓存） | 对比优势 |
| :---: | :--- | :---: | :---: | :--- |
| **256** | 处理延迟（cycles） | **221** | ~880 *（+64 帧缓存）* | **降低 ~75%** |
| | BRAM36 / DSP48 | 14.5 / 36 | ~9 / 36 | DSP 相同，延迟降低 4× |
| **1024** | 处理延迟（cycles） | **749** | ~3,170 *（+256 帧缓存）* | **降低 ~76%** |
| | BRAM36 / DSP48 | **18.0** / 48 | ~26 / 48 | **BRAM 省 ~30%**，DSP 相同 |
| **4096** | 处理延迟（cycles） | **2,861** | **12,441** *（+1,024 帧缓存）* | **降低 77.0%** |
| | BRAM36 / DSP48 | **71.0** / 60 | ~84 / 60 | **BRAM 省 ~15%**，DSP 相同 |
| **16384** | 处理延迟（cycles） | **11,273** | **49,324** *（+4,096 帧缓存）* | **降低 77.1%（快 4.4×）** |
| | BRAM36 / DSP48 | 328.0 / 72 *（128 / 63¹）* | **313** / **72** *（Vivado 实测）* | 100% 连续流资源相当 *（省 59% BRAM¹）* |
| | 复高斯 NMSE | **-73.56 dB**（$< 4$ LSB） | **-73.76 dB**（$\le 4$ LSB） | 定点精度完全相当 |
| **通用性** | 源码与架构 | **纯开源 SV（跨 FPGA/ASIC）** | 闭源仅限 Xilinx 器件 | 无需额外 4 路并串帧切换逻辑 |

> ¹ 单缓冲 50% 占空比 + 3 乘法器高斯复数乘版本在 Virtex-7（`xc7vx690t-ffg1927`）实测仅占 **128 BRAM36、63 DSP48**。详细对比与计算说明见 [docs/UltraFFT_IP_Guide.zh-CN.md](docs/UltraFFT_IP_Guide.zh-CN.md#63-与-4-xilinx-logicore-fft-v91-详细对比)。

---

## 目录结构

```text
UltraFFT/
├── README.md                        # 项目总览（英文，默认）
├── README.zh-CN.md                  # 项目总览（简体中文）
├── docs/
│   ├── UltraFFT_IP_Guide.md         # IP 参考手册（英文）
│   ├── UltraFFT_IP_Guide.zh-CN.md   # IP 参考手册（中文）
│   ├── images/
│   │   └── ultra_fft_gui.png        # IP 配置工具界面预览图
│   └── verification/
│       ├── testplan.md              # 6 维度 36 项测试点表（英文）
│       ├── testplan.zh-CN.md        # 6 维度 36 项测试点表（中文）
│       └── testplan.csv             # 机读测试点表格
├── model/
│   ├── ultra_fft.py                 # 浮点 & Bit-Accurate 定点参考模型
│   └── testbench.py                 # 算法级 OFDM 绘图脚本
├── rtl/
│   ├── rtl_generator/               # 参数化 SystemVerilog 生成器
│   │   ├── top.py                   # 生成器统一入口（CLI）
│   │   ├── gen_ultra_fft_top.py
│   │   ├── gen_ultra_fft_stage.py
│   │   ├── gen_ultra_fft_commutator.py
│   │   ├── gen_ultra_fft_butterfly.py
│   │   ├── gen_ultra_fft_tw_rom.py
│   │   └── gen_ultra_fft_bit_rev.py
│   └── ultra_fft_*.sv               # 生成的默认 16384 点 SystemVerilog RTL
├── tools/
│   └── ultra_fft_gui.py             # Vivado 风格 PyQt5 可视化 IP 配置工具
└── verification/
    ├── env/                         # Cocotb RM、Scoreboard、激励生成器、BFM
    ├── tests/                       # 单元与顶层 Cocotb 测试套件
    ├── regression/                  # 回归列表与自动化回归运行器
    │   ├── regression_list.json
    │   └── run_regression.py
    ├── tb_harness.sv                # 参数化 Cocotb 顶层 Harness
    ├── wave.do                      # Questa Analog 波形布局脚本
    ├── env.f                        # RTL 文件列表
    └── Makefile                     # lint / compile / run / regress / list / wave / clean
```

---

## 快速开始

### 1. 生成自定义配置 RTL（GUI 或 CLI）

可通过 Vivado 风格 PyQt5 可视化配置工具（`python3 tools/ultra_fft_gui.py`）实时查看 IP 符号、端口位宽、流水线延迟与 BRAM/DSP 资源估算并一键生成 RTL，或直接通过命令行生成：

![UltraFFT IP 配置工具界面](docs/images/ultra_fft_gui.png)

```bash
# 方式 A：启动 Vivado 风格可视化 IP 配置工具（实时查看端口、延迟、资源估算并一键生成）
python3 tools/ultra_fft_gui.py

# 方式 B：命令行生成（默认 16384 点、16-bit 数据/旋转因子 Q2.14、收敛舍入、自然序输出）
python3 rtl/rtl_generator/top.py

# 自定义 CLI 示例：4096 点、16-bit 数据、18-bit 旋转因子、关闭码位倒序
python3 rtl/rtl_generator/top.py --fft-point 4096 --data-width 16 --tw-width 18 --no-bit-rev --out-dir rtl_4096
```

### 2. 编译、运行指定用例与回归

`verification/Makefile` 提供统一的标准仿真入口，支持 `SIM=verilator`（默认）与 `SIM=questa`：

```bash
cd verification

# 静态 Lint 检查
make lint

# 编译 RTL + 测试台（支持 Verilator 或 Questa）
make compile                          # 默认 Verilator
make compile SIM=questa               # 使用 Questa (vlog -sv)

# 查看所有可用 Testcase ID 与回归集
make list

# 运行指定 Testcase（TC 支持测试 ID 或 cocotb 用例函数名）
make run TC=F-SIG-09                            # 运行 16384 点 OFDM 用例（Verilator）
make run TC=F-SIG-09 SIM=questa TRACE=1         # 使用 Questa 运行并导出 .wlf 波形
make run TC=test_impulse_offsets TRACE=1        # 按用例名运行并导出 .fst 波形

# 运行回归集（smoke / unit / functional / arithmetic / timing / param_matrix / p0 / full）
make regress SUITE=smoke
make regress SUITE=full SIM=questa

# 查看波形打开命令与清理构建产物
make wave SIM=questa
make clean
```

> 首次运行 cocotb 用例前，请确保 Python 虚拟环境已安装 `cocotb` 与 `numpy`：
> ```bash
> python3 -m venv verification/.venv
> verification/.venv/bin/pip install cocotb numpy
> ```
