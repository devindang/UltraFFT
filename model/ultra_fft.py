"""
UltraFFT — Configurable Floating-Point & Bit-Accurate Fixed-Point Reference Model
=================================================================================
4-way parallel radix-4 pipelined FFT matching the refactored RTL architecture.

Parameters (matching rtl/rtl_generator/top.py):
    fft_point  : 4^N (N >= 2), e.g. 16, 64, 256, 1024, 4096, 16384
    data_width : sample bit width per real/imag (default 16)
    frac_len   : fractional bits in fixed-point representation (default 12)
    tw_width   : twiddle factor bit width in Q2.(tw_width-2) (default 16 -> Q2.14)
    round_mode : "CONVERGENT" | "HALF_UP" | "TRUNCATE"
"""

import math
from dataclasses import dataclass
from typing import Optional, Sequence
import numpy as np


@dataclass
class UltraFFTConfig:
    """Configuration matching RTL generator parameters."""
    fft_point:  int = 16384
    data_width: int = 16
    frac_len:   int = 12
    tw_width:   int = 16
    round_mode: str = "CONVERGENT"

    @property
    def num_stages(self) -> int:
        return int(round(math.log(self.fft_point, 4)))

    @property
    def addr_width(self) -> int:
        return 2 * (self.num_stages - 1)

    @property
    def bank_depth(self) -> int:
        return self.fft_point // 4

    @property
    def scale(self) -> float:
        return float(1 << self.frac_len)

    @property
    def max_val(self) -> int:
        return (1 << (self.data_width - 1)) - 1

    @property
    def min_val(self) -> int:
        return -(1 << (self.data_width - 1))

    @property
    def tw_frac(self) -> int:
        return self.tw_width - 2

    @property
    def tw_scale(self) -> int:
        return 1 << self.tw_frac


def float_to_fixed_int(x: np.ndarray, cfg: UltraFFTConfig) -> tuple[np.ndarray, np.ndarray]:
    """Quantize complex float array to signed integer (re, im) arrays matching RTL input."""
    re = np.clip(np.round(np.real(x) * cfg.scale), cfg.min_val, cfg.max_val).astype(np.int64)
    im = np.clip(np.round(np.imag(x) * cfg.scale), cfg.min_val, cfg.max_val).astype(np.int64)
    return re, im


def float_to_fixed(x: np.ndarray, cfg: UltraFFTConfig) -> np.ndarray:
    """Convert float array to quantized complex float values."""
    re, im = float_to_fixed_int(x, cfg)
    return (re + 1j * im) / cfg.scale


def round_and_sat_int(val: np.ndarray, shift: int, cfg: UltraFFTConfig) -> np.ndarray:
    """Vectorized bit-accurate round + saturate on int64 array, matching ultra_fft_btf.sv."""
    v = np.asarray(val, dtype=np.int64)
    if shift == 0:
        shifted = v
    elif cfg.round_mode == "TRUNCATE":
        shifted = v >> shift
    elif cfg.round_mode == "HALF_UP":
        half = np.int64(1 << (shift - 1))
        shifted = (v + half) >> shift
    elif cfg.round_mode == "CONVERGENT":
        half = np.int64(1 << (shift - 1))
        tie_mask = np.int64((1 << shift) - 1)
        rnd = v + half
        tie = (v & tie_mask) == half
        rnd = np.where(tie, rnd & ~np.int64(1 << shift), rnd)
        shifted = rnd >> shift
    else:
        raise ValueError(f"Unknown round mode: {cfg.round_mode}")

    return np.clip(shifted, cfg.min_val, cfg.max_val).astype(np.int64)


class TwiddleROM:
    """Quarter-wave symmetry twiddle factor ROM matching ultra_fft_tw_rom.sv."""

    def __init__(self, cfg: UltraFFTConfig):
        self.cfg = cfg
        self.depth = cfg.fft_point // 4
        self.addr_bits = int(math.log2(cfg.fft_point))
        theta = 2.0 * np.pi * np.arange(self.depth, dtype=np.float64) / cfg.fft_point
        self._cos = np.cos(theta)
        self._sin = np.sin(theta)
        self._cos_int = np.round(self._cos * cfg.tw_scale).astype(np.int64)
        self._sin_int = np.round(self._sin * cfg.tw_scale).astype(np.int64)

    def lookup_vec(self, addrs: np.ndarray, fixed_point: bool = False):
        """Vectorized lookup of W_N^addr = exp(-j*2*pi*addr/N)."""
        addrs = np.asarray(addrs, dtype=np.int64) & (self.cfg.fft_point - 1)
        quad = (addrs >> (self.addr_bits - 2)) & 3
        rom_addr = addrs & (self.depth - 1)

        if fixed_point:
            c = self._cos_int[rom_addr]
            s = self._sin_int[rom_addr]
            re = np.where(quad == 0, c, np.where(quad == 1, -s, np.where(quad == 2, -c, s)))
            im = np.where(quad == 0, -s, np.where(quad == 1, -c, np.where(quad == 2, s, c)))
            return re.astype(np.int64), im.astype(np.int64)
        else:
            c = self._cos[rom_addr]
            s = self._sin[rom_addr]
            re = np.where(quad == 0, c, np.where(quad == 1, -s, np.where(quad == 2, -c, s)))
            im = np.where(quad == 0, -s, np.where(quad == 1, -c, np.where(quad == 2, s, c)))
            return re + 1j * im

    def lookup(self, addr: int) -> complex:
        return complex(self.lookup_vec(np.array([addr]), fixed_point=False)[0])


def _compute_addresses(stage: int, cfg: UltraFFTConfig, mode: str) -> np.ndarray:
    """Compute conflict-free bank addresses (4, bank_depth) matching RTL bit insertion."""
    n_cycles = cfg.bank_depth
    aw = cfg.addr_width
    cnt = np.arange(n_cycles, dtype=np.int64)

    if mode == "write":
        if stage == 0:
            return np.tile(cnt, (4, 1))
        insert_pos = 2 * (stage - 1)
    else:
        if stage == cfg.num_stages - 1:
            return np.tile(cnt, (4, 1))
        insert_pos = 2 * stage

    # Drop bottom 2 bits of cnt, split remaining (aw - 2) bits at insert_pos from MSB
    lower_len = (aw - 2) - insert_pos
    cnt_top = cnt >> 2  # aw - 2 bits
    upper_part = (cnt_top >> lower_len) << (lower_len + 2) if insert_pos > 0 else np.zeros_like(cnt)
    lower_part = cnt_top & ((1 << lower_len) - 1) if lower_len > 0 else np.zeros_like(cnt)

    addrs = np.zeros((4, n_cycles), dtype=np.int64)
    for b in range(4):
        addrs[b] = upper_part | (b << lower_len) | lower_part
    return addrs


def _reorder_sign(cfg: UltraFFTConfig) -> np.ndarray:
    """Compute Xie & Fu mod-4 bank barrel-shift sign for each cycle."""
    cnt = np.arange(cfg.bank_depth, dtype=np.int64)
    acc = np.zeros_like(cnt)
    for p in range(cfg.addr_width // 2):
        acc += (cnt >> (2 * p)) & 3
    return acc & 3


def _twiddle_addr(stage: int, cfg: UltraFFTConfig) -> np.ndarray:
    cnt = np.arange(cfg.bank_depth, dtype=np.int64)
    if stage >= cfg.num_stages - 1:
        return np.zeros_like(cnt)
    mask_bits = cfg.addr_width - 2 * stage
    mask = (1 << mask_bits) - 1
    return ((cnt & mask) << (2 * stage)) & (cfg.fft_point - 1)


def _commute_array(din: np.ndarray, wr_addrs: np.ndarray, rd_addrs: np.ndarray, sign: np.ndarray) -> np.ndarray:
    """Conflict-free 4-bank RAM write + read + barrel-shift reorder."""
    n_cycles = din.shape[1]
    ram = np.zeros((4, n_cycles), dtype=din.dtype)
    idx = np.arange(n_cycles)

    for bank in range(4):
        src_lane = (bank - sign) & 3
        addr = wr_addrs[src_lane, idx]
        ram[bank, addr] = din[src_lane, idx]

    rd_bank = np.zeros((4, n_cycles), dtype=din.dtype)
    for bank in range(4):
        src_lane = (bank - sign) & 3
        addr = rd_addrs[src_lane, idx]
        rd_bank[bank] = ram[bank, addr]

    out = np.zeros((4, n_cycles), dtype=din.dtype)
    for lane in range(4):
        src_bank = (lane + sign) & 3
        out[lane] = rd_bank[src_bank, idx]
    return out


def fft_stage(
    din: np.ndarray,
    stage: int,
    cfg: UltraFFTConfig,
    tw_rom: TwiddleROM,
    fixed_point: bool = False,
    scale_shift: int = 0,
) -> np.ndarray:
    """Process one radix-4 FFT stage (floating-point or bit-accurate fixed-point)."""
    sign = _reorder_sign(cfg)
    wr_addrs = _compute_addresses(stage, cfg, mode="write")
    rd_addrs = _compute_addresses(stage, cfg, mode="read")
    tw_base = _twiddle_addr(stage, cfg)

    if not fixed_point:
        btf_din = _commute_array(din, wr_addrs, rd_addrs, sign)
        d1, d2, d3, d4 = btf_din[0], btf_din[1], btf_din[2], btf_din[3]
        tw2 = tw_rom.lookup_vec(tw_base, fixed_point=False)
        tw3 = tw_rom.lookup_vec(tw_base * 2, fixed_point=False)
        tw4 = tw_rom.lookup_vec(tw_base * 3, fixed_point=False)

        btf1 = d1 + d2 + d3 + d4
        btf2 = (d1 - 1j * d2 - d3 + 1j * d4) * tw2
        btf3 = (d1 - d2 + d3 - d4) * tw3
        btf4 = (d1 + 1j * d2 - d3 - 1j * d4) * tw4
        dout = np.vstack((btf1, btf2, btf3, btf4))
        if scale_shift > 0:
            dout = dout / float(1 << scale_shift)
        return dout

    # Bit-accurate fixed-point mode: din is (4, N) complex of int64 (real, imag) or tuple
    re_in, im_in = din
    btf_re = _commute_array(re_in, wr_addrs, rd_addrs, sign)
    btf_im = _commute_array(im_in, wr_addrs, rd_addrs, sign)

    r1, r2, r3, r4 = btf_re[0], btf_re[1], btf_re[2], btf_re[3]
    i1, i2, i3, i4 = btf_im[0], btf_im[1], btf_im[2], btf_im[3]

    add1_r = r1 + r2 + r3 + r4
    add1_i = i1 + i2 + i3 + i4
    add2_r = r1 + i2 - r3 - i4
    add2_i = i1 - r2 - i3 + r4
    add3_r = r1 - r2 + r3 - r4
    add3_i = i1 - i2 + i3 - i4
    add4_r = r1 - i2 - r3 + i4
    add4_i = i1 + r2 - i3 - r4

    if stage == cfg.num_stages - 1:
        tw2_r = np.full_like(r1, cfg.tw_scale)
        tw2_i = np.zeros_like(r1)
        tw3_r, tw3_i = tw2_r, tw2_i
        tw4_r, tw4_i = tw2_r, tw2_i
    else:
        tw2_r, tw2_i = tw_rom.lookup_vec(tw_base, fixed_point=True)
        tw3_r, tw3_i = tw_rom.lookup_vec(tw_base * 2, fixed_point=True)
        tw4_r, tw4_i = tw_rom.lookup_vec(tw_base * 3, fixed_point=True)

    mul2_r = add2_r * tw2_r - add2_i * tw2_i
    mul2_i = add2_r * tw2_i + add2_i * tw2_r
    mul3_r = add3_r * tw3_r - add3_i * tw3_i
    mul3_i = add3_r * tw3_i + add3_i * tw3_r
    mul4_r = add4_r * tw4_r - add4_i * tw4_i
    mul4_i = add4_r * tw4_i + add4_i * tw4_r

    shift_add = int(scale_shift)
    shift_mul = cfg.tw_frac + int(scale_shift)

    out_re = np.vstack((
        round_and_sat_int(add1_r, shift_add, cfg),
        round_and_sat_int(mul2_r, shift_mul, cfg),
        round_and_sat_int(mul3_r, shift_mul, cfg),
        round_and_sat_int(mul4_r, shift_mul, cfg),
    ))
    out_im = np.vstack((
        round_and_sat_int(add1_i, shift_add, cfg),
        round_and_sat_int(mul2_i, shift_mul, cfg),
        round_and_sat_int(mul3_i, shift_mul, cfg),
        round_and_sat_int(mul4_i, shift_mul, cfg),
    ))
    return out_re, out_im


def fft_rev(din, cfg: UltraFFTConfig, fixed_point: bool = False):
    """Digit reversal stage reordering output to natural order."""
    n_cycles = cfg.bank_depth
    cnt = np.arange(n_cycles, dtype=np.int64)
    sign = _reorder_sign(cfg)
    wr_addrs = np.tile(cnt, (4, 1))

    num_pairs = cfg.addr_width // 2
    rev_lower = np.zeros_like(cnt)
    for p in range(num_pairs - 1):
        pair = (cnt >> (2 * p)) & 3
        rev_lower = (rev_lower << 2) | pair

    rd_addrs = np.zeros((4, n_cycles), dtype=np.int64)
    for b in range(4):
        rd_addrs[b] = (b << (cfg.addr_width - 2)) | rev_lower

    if fixed_point:
        re_in, im_in = din
        return (
            _commute_array(re_in, wr_addrs, rd_addrs, sign),
            _commute_array(im_in, wr_addrs, rd_addrs, sign),
        )
    return _commute_array(din, wr_addrs, rd_addrs, sign)


def ultra_fft(
    x: np.ndarray,
    cfg: Optional[UltraFFTConfig] = None,
    apply_rev: bool = True,
    fixed_point: bool = False,
    scale_sch: Optional[Sequence[int]] = None,
) -> np.ndarray:
    """Compute FFT using the UltraFFT architecture.

    If fixed_point=True, performs exact bit-accurate integer simulation matching
    the RTL (returns float array divided by 2^frac_len).
    """
    if cfg is None:
        cfg = UltraFFTConfig()

    if scale_sch is None:
        scale_sch = [0] * cfg.num_stages
    elif len(scale_sch) != cfg.num_stages:
        raise ValueError(f"scale_sch length {len(scale_sch)} != num_stages {cfg.num_stages}")

    tw_rom = TwiddleROM(cfg)

    if x.ndim == 1:
        din = np.reshape(x, (4, cfg.bank_depth), order="F")
    else:
        din = x.copy()

    if fixed_point:
        data = float_to_fixed_int(din, cfg)
        for s in range(cfg.num_stages):
            data = fft_stage(data, s, cfg, tw_rom, fixed_point=True, scale_shift=scale_sch[s])
        if apply_rev:
            data = fft_rev(data, cfg, fixed_point=True)
        return (data[0] + 1j * data[1]) / cfg.scale

    data = din
    for s in range(cfg.num_stages):
        data = fft_stage(data, s, cfg, tw_rom, fixed_point=False, scale_shift=scale_sch[s])
    if apply_rev:
        data = fft_rev(data, cfg, fixed_point=False)
    return data


def ultra_fft_1d(
    x: np.ndarray,
    cfg: Optional[UltraFFTConfig] = None,
    apply_rev: bool = True,
    fixed_point: bool = False,
    scale_sch: Optional[Sequence[int]] = None,
) -> np.ndarray:
    result = ultra_fft(x, cfg, apply_rev=apply_rev, fixed_point=fixed_point, scale_sch=scale_sch)
    return result.flatten(order="F")
