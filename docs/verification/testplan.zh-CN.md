# UltraFFT v1.0 — 验证测试点分解表（Verification Testplan）

[English](testplan.md) | 简体中文

**作者：** Devin & Gemini

> **判定总准则**：
> - **RM 逐 bit 硬基准**：所有功能、算术、时序、参数化用例均以定点参考模型 [model/ultra_fft.py](../../model/ultra_fft.py)（`fixed_point=True`）为 Golden RM，要求每个复数输出点满足 **0 LSB 逐 bit 一致**。
> - **浮点算法软基准**：同步对比双精度 `numpy.fft.fft / 2^Σscale`，校核最大 LSB 误差与 NMSE / SQNR。
> - **控制与协议检查**：校核 `dout_start` 对齐与周期延迟、`dout_vld` 连续性、`sts_ovflo_stg` / `sts_ovflo` 精确置位。

---

## 1. 维度一：子模块级单元测试（Unit-Level，`tests/test_unit_blocks.py`）

| ID | 优先级 | 所属回归集 | 被测模块 | 测试点 | 激励构造 | 预期结果与 RM 比对准则 |
| :--- | :---: | :---: | :--- | :--- | :--- | :--- |
| `U-TW-01` | P1 | `unit` | `ultra_fft_tw_rom` | 全地址与四象限重构遍历 | 顺序遍历 `full_addr = 0 .. N-1`，覆盖 $Q_0..Q_3$ 及边界点 $0, N/4, N/2, 3N/4, N/4\pm 1$ | 延迟严格 2 拍；四象限基准点精确等于 $\pm 2^{TW-2}$；全表与 `TwiddleROM.lookup_vec(fixed_point=True)` **0 LSB 一致** |
| `U-BTF-01` | P1 | `unit` | `ultra_fft_btf` | 基 4 蝶形矩阵符号与旋转 | 单位矩阵 $0.25\mathbf{I}_4$ + 200 组随机复数 + 多象限旋转因子 | 延迟严格 3 拍；`ov_dout1..4`、`o_vld`、`o_start`、`o_ovflo` 同拍对齐；与定点蝶形 RM **0 LSB 一致** |
| `U-BTF-02` | P1 | `unit` | `ultra_fft_btf` | 收敛舍入 `.5` 中点 Tie-Break | 构造正/负精确半整数（$\pm 0.5, \pm 1.5, \pm 2.5, \pm 3.5$ LSB），覆盖 `scale = 1..3` | `CONVERGENT` 向偶数舍入（无偏置）；与 RM **0 LSB 一致** |
| `U-BTF-03` | P1 | `unit` | `ultra_fft_btf` | 8 路实/虚部独立正负饱和 | 分别定向令 Lane 0..3 实部/虚部单路正溢或负溢 + 极值 `-32768` 累加 | 溢出分量钳位至 `MAX_POS`/`MIN_NEG`，其余分量零污染，`o_ovflo` 精准拉高 1 拍；与 RM **0 LSB 一致** |
| `U-COM-01` | P1 | `unit` | `ultra_fft_commutator` | 无冲突地址映射与乒乓保真 | 唯一索引编码 `x[n]` 连续送 3 帧（`STAGE=1`） | 输出与 `_commute_array` 逐拍逐 Lane **0 LSB 一致**，`rd_cnt`/`rd_vld`/`rd_start`/`rd_data_flat` 同拍对齐 |
| `U-REV-01` | P1 | `unit` | `ultra_fft_bit_rev` | 四进制码位倒序与延迟安全 | 唯一索引编码 `x[k] = k` 背靠背连续送 3 帧 | 输出严格还原四进制逆序，延迟 `RD_SIGN_REV + 6`，帧间零串扰；与 `fft_rev` RM **0 LSB 一致** |

---

## 2. 维度二：数学性质与经典信号激励（Top Functional，`tests/test_top_functional.py`）

| ID | 优先级 | 所属回归集 | 测试点 | 激励构造 | 预期结果与 RM 比对准则 |
| :--- | :---: | :---: | :--- | :--- | :--- |
| `F-SIG-01` | P0 | `smoke`, `functional` | 全零输入（零偏置） | 全 0 复数输入，`scale=[0]*M` 与 `[1]*M` | 输出严格全 0（`max = 0 LSB`），`sts_ovflo = 0`，与 RM **0 LSB 一致** |
| `F-SIG-02` | P0 | `smoke`, `functional` | 单位冲激（$n=0$ 与跨 Lane 偏移） | $x[n_0]=1.0$，$n_0 \in \{0, 1, 2, 3, 4, N/4-1, N/2, N-1\}$，`scale=[0]*M` | $n_0=0$ 全频点恒为 $1+j0$；$n_0>0$ 呈精确线性相位旋转；与 RM **0 LSB 一致** |
| `F-SIG-03` | P0 | `functional` | 直流（DC）与 Nyquist 频点 | $x[n]=A$ 与 $x[n]=A(-1)^n$（$A \in \{+1.0, -1.0, +7.5, -8.0\}$），`scale=[2]*M` | 能量集中于 $k=0$ 或 $k=N/2$，幅值精确等于 $A$，0 溢出；与 RM **0 LSB 一致** |
| `F-SIG-04` | P0 | `smoke`, `functional` | 单音复指数（多频点覆盖） | $A e^{j2\pi k_0 n/N}$，$k_0 \in \{1, 2, 3, 7, N/4, N/2-1, 3N/4, N-1\}$，`scale=[2]*M` | 仅 $k=k_0$ 出现尖峰 $A$，SFDR $> 70\text{ dB}$；与 RM **0 LSB 一致** |
| `F-SIG-05` | P1 | `functional` | 非整数周期单音（频谱泄漏） | $A e^{j2\pi (k_0 + 0.37) n/N}$，`scale=[1]*M` | 标准 sinc 泄漏频谱，与浮点误差 $\le 4.5$ LSB，与 RM **0 LSB 一致** |
| `F-SIG-06` | P1 | `functional` | 线性叠加与实信号共轭对称 | ① $x_1, x_2$ 与 $0.5(x_1+x_2)$；② 纯实随机信号 $x[n]\in\mathbb{R}$ | 满足线性叠加与 Hermitian 共轭对称 $X[N-k]\approx X^*[k]$；与 RM **0 LSB 一致** |
| `F-SIG-07` | P1 | `functional` | 线性调频 Chirp 扫频 | $x[n] = A e^{j\pi n^2 / N}$ 全频带扫频，`scale=[1]*M` | 全频带近似平坦幅度谱，覆盖所有旋转因子路径；与 RM **0 LSB 一致** |
| `F-SIG-08` | P0 | `functional` | 复高斯白噪声（16384 点基准） | 连续 2 帧 $r,i\sim\mathcal{N}(0,1)$（`fix16_12`），`scale=[1]*7` | 与 RM **0 LSB 一致**；对比浮点单路最大误差 **$< 4$ LSB**，NMSE **$\le -72.0\text{ dB}$**（实测 `-73.56 dB`） |
| `F-SIG-09` | P0 | `smoke`, `functional` | 宽带 OFDM（QPSK + 16QAM，16384 点） | 连续发送 QPSK（3072 SC）与 16QAM（1200 SC）OFDM 符号，`scale=[1]*7` | 与 RM **0 LSB 一致**；SQNR $> 55\text{ dB}$（实测 `61-62 dB`），0 溢出 |
| `F-SIG-10` | P1 | `functional` | 强弱双音动态范围（宽带检测场景） | 强单音 $A_1=1.5$ + 低 60 dB 弱单音 $A_2=2^{-9}$，`scale=[1]*M` | 弱单音在目标频点峰值信噪比 $> 15\text{ dB}$ 清晰可辨；与 RM **0 LSB 一致** |

---

## 3. 维度三：定点算术、缩放与溢出（Top Arithmetic，`tests/test_top_arithmetic.py`）

| ID | 优先级 | 所属回归集 | 测试点 | 激励构造 | 预期结果与 RM 比对准则 |
| :--- | :---: | :---: | :--- | :--- | :--- |
| `A-SCL-01` | P0 | `arithmetic` | 非均匀逐级 `cfg_scale` 路由 | 同一随机激励分别测 4 组不对称缩放配置 | 每组与对应 `scale_sch` 的 RM **0 LSB 一致**，溢出掩码精确匹配 |
| `A-SCL-02` | P0 | `arithmetic` | 满量程极值 `0x8000` / `0x7FFF` | 全 `MIN_NEG` / 全 `MAX_POS` / 交替极值，分别测 `[2]*M` 与 `[1]*M` | `[2]*M` 下 0 溢出无回绕；`[1]*M` 下正确饱和钳位无符号翻转；与 RM **0 LSB 一致** |
| `A-OVF-01` | P0 | `arithmetic` | 逐级定向溢出与 `sts_ovflo_stg` | 梯度直流激励，分别定向仅在第 $s$ 级（$s=0..M-1$）首次触发溢出 | `sts_ovflo_stg[s]` 精确置 1、前级保持 0、`sts_ovflo=1`；输出与饱和 RM **0 LSB 一致** |
| `A-RND-01` | P1 | `arithmetic` | 舍入模式统计偏置验证 | 4 帧高斯白噪声统计平均量化误差 | 与 RM **0 LSB 一致**；`CONVERGENT` 误差均值 $< 0.15$ LSB |

---

## 4. 维度四：时序控制流、复位与乒乓缓存（Top Timing，`tests/test_top_timing.py`）

| ID | 优先级 | 所属回归集 | 测试点 | 激励构造 | 预期结果与 RM 比对准则 |
| :--- | :---: | :---: | :--- | :--- | :--- |
| `T-STR-01` | P0 | `smoke`, `timing` | 单帧精确延迟与尾拍检查 | 复位后空 5 拍 → 单帧随机激励 → 空闲至输出结束 | `dout_start` 精确出现在第 $L_{\text{rev}}$（或 $L_{\text{no\_rev}}$）拍；`dout_vld` 连续恰好 $N/4$ 拍；输出与 RM **0 LSB 一致** |
| `T-STR-02` | P0 | `smoke`, `timing` | 5 帧无间隙背靠背连续流 | 无间隔连送 5 帧异构信号（冲激 / 单音 / QPSK / 16QAM / 高斯） | `dout_vld` 连续 $5N/4$ 拍无毛刺；5 个 `dout_start` 间隔精确 $N/4$ 拍；5 帧全部 **0 LSB 一致**，零串扰 |
| `T-STR-03` | P0 | `timing` | 连续帧 `din_start=1` vs `0` 一致性 | 连续 3 帧，`din_start = [1, 0, 1]` | 3 帧均 **0 LSB 一致**，无 1 拍相位漂移，`dout_start` 正常产生 3 次 |
| `T-STR-04` | P0 | `timing` | 可变帧间空闲间隔（Inter-Frame Gap） | 发送 5 帧，帧间分别插入 `1, 2, 3, N/8, N+32` 拍空闲 | 5 帧均 **0 LSB 一致**，每帧独立输出连续 $N/4$ 拍，延迟严格恒定 |
| `T-RST-01` | P0 | `timing` | 流水线运行中随机复位恢复 | 在写中途、流水级、`bit_rev` 输出期打断拉高 `rst` 3 拍，再重送检验帧 | 复位时输出立即清零；复位后新帧 **0 LSB 一致**，无旧 RAM 脏数据泄漏 |
| `T-CFG-01` | P1 | `timing` | 排空后帧间动态切换 `cfg_scale` | Frame 0 用 `[1]*M`，待输出排空后切为 `[2]*M` 送 Frame 1 | 两帧各自按新 `cfg_scale` 与 RM **0 LSB 一致** |
| `T-BUB-01` | P1 | `timing` | 帧内早期空拍边界核验 | 在 Stage 0 `RD_SIGN` 之前插入少量 `din_vld=0` 空拍 | 写侧流水正确吸收早期空拍，输出仍与 RM **0 LSB 一致** |

---

## 5. 维度五：参数化 IP 生成矩阵（Parameter Matrix，`regression_list.json`）

| ID | 优先级 | `FFT_POINT` | `DATA_W` | `TW_W` | `ROUND_MODE` | `ENABLE_BIT_REV` | 重点覆盖 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `P-MAT-01` | P0 | 16 | 16 | 16 | `CONVERGENT` | `True` | 最小点数边界 `CNT_WIDTH=2`、`gen_wr_min`/`num_pairs=1` |
| `P-MAT-02` | P0 | 64 | 16 | 16 | `CONVERGENT` | `True` | 3 级结构，首次进入 `gen_wr_mid`/`gen_rd_mid` |
| `P-MAT-03` | P0 | 256 | 12 | 14 | `HALF_UP` | `True` | 窄位宽、非对称 `DATA_W != TW_W`、`HALF_UP` |
| `P-MAT-04` | P0 | 1024 | 18 | 18 | `TRUNCATE` | `False` | 关闭码位倒序（`apply_rev=False`）、18-bit、`TRUNCATE` |
| `P-MAT-05` | P0 | 4096 | 16 | 16 | `CONVERGENT` | `True` | 经典 4096 点 6 级配置 |
| `P-MAT-06` | P0 | 16384 | 16 | 16 | `CONVERGENT` | `True` | 默认全规模 7 级配置 |
| `P-MAT-07` | P1 | 256 | 24 | 24 | `CONVERGENT` | `True` | 高精度 24-bit（`PROD_WIDTH=51`） |
| `P-NEG-01` | P1 | 非法参数 | — | — | — | — | `top.py` 负向参数拦截（非 $4^m$、越界位宽、非法舍入） |

---

## 6. 维度六：代码质量与综合签核（Lint & FPGA Sign-off）

| ID | 优先级 | 检查项 | 验证方法 | 预期结果 |
| :--- | :---: | :--- | :--- | :--- |
| `Q-LNT-01` | P0 | 全矩阵静态 Lint | 对 `P-MAT-01..07` 全部运行 `verilator --lint-only -Wall` | 0 Error、0 Warning |
| `Q-SYN-01` | P2 | Vivado 综合资源检查 | `synth_design` 核查 BRAM / DSP48 推断报告 | 4-Bank RAM 与 ROM 映射 BRAM，蝶形乘映射 DSP48，末级无 ROM |
| `Q-STA-01` | P2 | Vivado 静态时序签核 | 约束目标时钟（184.32 MHz / 200 MHz） | WNS $\ge 0$，WHS $\ge 0$ |
