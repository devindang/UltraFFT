"""
UltraFFT Bit-Accurate Reference Model (RM) & Scoreboard for Cocotb Verification
===============================================================================
Wraps model/ultra_fft.py for cycle- and bit-exact RTL comparison across any
generated IP configuration (FFT_POINT, DATA_WIDTH, TW_WIDTH, ROUND_MODE, ENABLE_BIT_REV).
"""

import math
import os
import sys
from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np

_VERIF_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ROOT_DIR = os.path.dirname(_VERIF_DIR)
_MODEL_DIR = os.path.join(_ROOT_DIR, "model")
_GEN_DIR = os.path.join(_ROOT_DIR, "rtl", "rtl_generator")

for _p in (_MODEL_DIR, _GEN_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ultra_fft import (
    TwiddleROM,
    UltraFFTConfig,
    _commute_array,
    _compute_addresses,
    _reorder_sign,
    _twiddle_addr,
    fft_rev,
    float_to_fixed_int,
    round_and_sat_int,
)
from gen_ultra_fft_bit_rev import _compute_bit_rev_rd_sign


def load_env_config() -> tuple[UltraFFTConfig, bool]:
    """Load DUT configuration from ULTRAFFT_* environment variables."""
    fft_point = int(os.environ.get("ULTRAFFT_FFT_POINT", "16384"))
    data_width = int(os.environ.get("ULTRAFFT_DATA_WIDTH", "16"))
    default_frac = max(1, data_width - 4)
    frac_len = int(os.environ.get("ULTRAFFT_FRAC_LEN", str(default_frac)))
    tw_width = int(os.environ.get("ULTRAFFT_TW_WIDTH", "16"))
    round_mode = os.environ.get("ULTRAFFT_ROUND_MODE", "CONVERGENT")
    enable_bit_rev = os.environ.get("ULTRAFFT_ENABLE_BIT_REV", "1").lower() in ("1", "true", "yes")

    cfg = UltraFFTConfig(
        fft_point=fft_point,
        data_width=data_width,
        frac_len=frac_len,
        tw_width=tw_width,
        round_mode=round_mode,
    )
    return cfg, enable_bit_rev


def compute_expected_latency(fft_point: int, enable_bit_rev: bool = True) -> int:
    """Exact cycle latency from din_start sampling edge to dout_start output edge."""
    num_stages = int(math.log2(fft_point)) // 2
    cnt_width = int(math.log2(fft_point // 4))
    cnt_max = (fft_point // 4) - 1
    rd_signs = [min(3 << (cnt_width - 2 * (1 if s == 0 else s)), cnt_max) for s in range(num_stages)]
    lat_no_rev = 1 + sum(rd_signs) + (num_stages - 1) * 12 + 9 + 1
    if not enable_bit_rev:
        return lat_no_rev
    rev_rd = _compute_bit_rev_rd_sign(fft_point)
    return lat_no_rev + rev_rd + 6


@dataclass
class RMResult:
    """Complete expected prediction from the Reference Model for one frame."""
    exp_re_int: np.ndarray        # (N,) int64 bit-exact expected real output
    exp_im_int: np.ndarray        # (N,) int64 bit-exact expected imag output
    exp_complex: np.ndarray       # (N,) complex128 (= (re + j*im) / 2^frac_len)
    ref_float: np.ndarray         # (N,) complex128 floating-point numpy.fft / 2^sum(scale)
    ovflo_stg_mask: int           # bitmask: bit s == 1 if stage s overflowed on any cycle
    any_ovflo: bool


class FFTReferenceModel:
    """Bit-accurate Golden Reference Model matching refactored UltraFFT RTL."""

    def __init__(self, cfg: UltraFFTConfig, enable_bit_rev: bool = True):
        self.cfg = cfg
        self.enable_bit_rev = enable_bit_rev
        self.tw_rom = TwiddleROM(cfg)

    def _round_and_sat_with_ovflo(self, val: np.ndarray, shift: int) -> tuple[np.ndarray, bool]:
        v = np.asarray(val, dtype=np.int64)
        if shift == 0:
            shifted = v
        elif self.cfg.round_mode == "TRUNCATE":
            shifted = v >> shift
        elif self.cfg.round_mode == "HALF_UP":
            half = np.int64(1 << (shift - 1))
            shifted = (v + half) >> shift
        elif self.cfg.round_mode == "CONVERGENT":
            half = np.int64(1 << (shift - 1))
            tie_mask = np.int64((1 << shift) - 1)
            rnd = v + half
            tie = (v & tie_mask) == half
            rnd = np.where(tie, rnd & ~np.int64(1 << shift), rnd)
            shifted = rnd >> shift
        else:
            raise ValueError(f"Unknown round mode: {self.cfg.round_mode}")

        ovflo = bool(np.any((shifted > self.cfg.max_val) | (shifted < self.cfg.min_val)))
        sat = np.clip(shifted, self.cfg.min_val, self.cfg.max_val).astype(np.int64)
        return sat, ovflo

    def predict_from_int(
        self,
        re_1d: np.ndarray,
        im_1d: np.ndarray,
        scale_sch: Sequence[int],
        apply_rev: Optional[bool] = None,
    ) -> RMResult:
        """Run bit-exact fixed-point RM directly from signed int64 input arrays."""
        if apply_rev is None:
            apply_rev = self.enable_bit_rev
        if len(scale_sch) != self.cfg.num_stages:
            raise ValueError(f"scale_sch length {len(scale_sch)} != num_stages {self.cfg.num_stages}")

        re_4 = np.asarray(re_1d, dtype=np.int64).reshape((4, self.cfg.bank_depth), order="F")
        im_4 = np.asarray(im_1d, dtype=np.int64).reshape((4, self.cfg.bank_depth), order="F")
        sign = _reorder_sign(self.cfg)
        ovflo_mask = 0

        for s in range(self.cfg.num_stages):
            wr_addrs = _compute_addresses(s, self.cfg, mode="write")
            rd_addrs = _compute_addresses(s, self.cfg, mode="read")
            tw_base = _twiddle_addr(s, self.cfg)

            btf_re = _commute_array(re_4, wr_addrs, rd_addrs, sign)
            btf_im = _commute_array(im_4, wr_addrs, rd_addrs, sign)
            r1, r2, r3, r4 = btf_re[0], btf_re[1], btf_re[2], btf_re[3]
            i1, i2, i3, i4 = btf_im[0], btf_im[1], btf_im[2], btf_im[3]

            add1_r, add1_i = r1 + r2 + r3 + r4, i1 + i2 + i3 + i4
            add2_r, add2_i = r1 + i2 - r3 - i4, i1 - r2 - i3 + r4
            add3_r, add3_i = r1 - r2 + r3 - r4, i1 - i2 + i3 - i4
            add4_r, add4_i = r1 - i2 - r3 + i4, i1 + r2 - i3 - r4

            if s == self.cfg.num_stages - 1:
                tw2_r = np.full_like(r1, self.cfg.tw_scale)
                tw2_i = np.zeros_like(r1)
                tw3_r, tw3_i, tw4_r, tw4_i = tw2_r, tw2_i, tw2_r, tw2_i
            else:
                tw2_r, tw2_i = self.tw_rom.lookup_vec(tw_base, fixed_point=True)
                tw3_r, tw3_i = self.tw_rom.lookup_vec(tw_base * 2, fixed_point=True)
                tw4_r, tw4_i = self.tw_rom.lookup_vec(tw_base * 3, fixed_point=True)

            mul2_r, mul2_i = add2_r * tw2_r - add2_i * tw2_i, add2_r * tw2_i + add2_i * tw2_r
            mul3_r, mul3_i = add3_r * tw3_r - add3_i * tw3_i, add3_r * tw3_i + add3_i * tw3_r
            mul4_r, mul4_i = add4_r * tw4_r - add4_i * tw4_i, add4_r * tw4_i + add4_i * tw4_r

            sh_add = int(scale_sch[s])
            sh_mul = self.cfg.tw_frac + int(scale_sch[s])

            o1r, f1 = self._round_and_sat_with_ovflo(add1_r, sh_add)
            o1i, f2 = self._round_and_sat_with_ovflo(add1_i, sh_add)
            o2r, f3 = self._round_and_sat_with_ovflo(mul2_r, sh_mul)
            o2i, f4 = self._round_and_sat_with_ovflo(mul2_i, sh_mul)
            o3r, f5 = self._round_and_sat_with_ovflo(mul3_r, sh_mul)
            o3i, f6 = self._round_and_sat_with_ovflo(mul3_i, sh_mul)
            o4r, f7 = self._round_and_sat_with_ovflo(mul4_r, sh_mul)
            o4i, f8 = self._round_and_sat_with_ovflo(mul4_i, sh_mul)

            if any((f1, f2, f3, f4, f5, f6, f7, f8)):
                ovflo_mask |= 1 << s

            re_4 = np.vstack((o1r, o2r, o3r, o4r))
            im_4 = np.vstack((o1i, o2i, o3i, o4i))

        if apply_rev:
            re_4, im_4 = fft_rev((re_4, im_4), self.cfg, fixed_point=True)

        exp_re = re_4.flatten(order="F")
        exp_im = im_4.flatten(order="F")
        exp_cplx = (exp_re + 1j * exp_im) / self.cfg.scale

        # Floating-point reference on exact same quantized input
        din_q = (np.asarray(re_1d, dtype=np.float64) + 1j * np.asarray(im_1d, dtype=np.float64)) / self.cfg.scale
        ref_flt = np.fft.fft(din_q) / float(1 << int(sum(scale_sch)))
        if not apply_rev:
            # Reorder natural-order numpy.fft into radix-4 digit-reversed order for direct comparison
            idx = np.arange(self.cfg.fft_point, dtype=np.int64)
            rev_idx = np.zeros_like(idx)
            for p in range(self.cfg.num_stages):
                rev_idx = (rev_idx << 2) | ((idx >> (2 * p)) & 3)
            ref_flt = ref_flt[rev_idx]

        return RMResult(
            exp_re_int=exp_re,
            exp_im_int=exp_im,
            exp_complex=exp_cplx,
            ref_float=ref_flt,
            ovflo_stg_mask=ovflo_mask,
            any_ovflo=(ovflo_mask != 0),
        )

    def predict_from_float(
        self,
        td_float: np.ndarray,
        scale_sch: Sequence[int],
        apply_rev: Optional[bool] = None,
    ) -> tuple[np.ndarray, np.ndarray, RMResult]:
        """Quantize float input and return (re_in_int, im_in_int, RMResult)."""
        re_i, im_i = float_to_fixed_int(td_float, self.cfg)
        res = self.predict_from_int(re_i, im_i, scale_sch=scale_sch, apply_rev=apply_rev)
        return re_i, im_i, res

    def pack_scale_sch(self, scale_sch: Sequence[int]) -> int:
        val = 0
        for s, sc in enumerate(scale_sch):
            val |= (int(sc) & 0x3) << (2 * s)
        return val

    def pack_lanes_int(self, re_4: Sequence[int], im_4: Sequence[int]) -> int:
        mask = (1 << self.cfg.data_width) - 1
        bus_w = 2 * self.cfg.data_width
        word = 0
        for lane in range(4):
            lw = ((int(im_4[lane]) & mask) << self.cfg.data_width) | (int(re_4[lane]) & mask)
            word |= lw << (lane * bus_w)
        return word

    def unpack_lanes_int(self, flat_val: int) -> tuple[np.ndarray, np.ndarray]:
        dw = self.cfg.data_width
        mask = (1 << dw) - 1
        sign_bit = 1 << (dw - 1)
        full = 1 << dw
        bus_w = 2 * dw
        re = np.zeros(4, dtype=np.int64)
        im = np.zeros(4, dtype=np.int64)
        for lane in range(4):
            lw = (flat_val >> (lane * bus_w)) & ((1 << bus_w) - 1)
            re_u = lw & mask
            im_u = (lw >> dw) & mask
            re[lane] = re_u - full if (re_u & sign_bit) else re_u
            im[lane] = im_u - full if (im_u & sign_bit) else im_u
        return re, im


class FFTScoreboard:
    """Bit-accurate & algorithmic scoreboard comparing DUT frames against RMResult."""

    def __init__(self, rm: FFTReferenceModel, log=None):
        self.rm = rm
        self.cfg = rm.cfg
        self.log = log

    def check_frame(
        self,
        act_re_int: np.ndarray,
        act_im_int: np.ndarray,
        rm_res: RMResult,
        label: str = "",
        max_float_lsb: Optional[float] = None,
        min_sqnr_db: Optional[float] = None,
        act_ovflo_stg_mask: Optional[int] = None,
        check_ovflo_exact: bool = False,
    ) -> dict:
        """Compare captured integer output against RM bit-exact and floating-point metrics."""
        act_re = np.asarray(act_re_int, dtype=np.int64)
        act_im = np.asarray(act_im_int, dtype=np.int64)

        diff_re = np.abs(act_re - rm_res.exp_re_int)
        diff_im = np.abs(act_im - rm_res.exp_im_int)
        max_lsb_re = int(np.max(diff_re))
        max_lsb_im = int(np.max(diff_im))
        max_lsb_rm = max(max_lsb_re, max_lsb_im)

        # Floating-point comparison metrics
        act_cplx = (act_re + 1j * act_im) / self.cfg.scale
        err_flt = act_cplx - rm_res.ref_float
        flt_max_lsb_re = float(np.max(np.abs(np.real(err_flt))) * self.cfg.scale)
        flt_max_lsb_im = float(np.max(np.abs(np.imag(err_flt))) * self.cfg.scale)
        flt_max_lsb = max(flt_max_lsb_re, flt_max_lsb_im)

        sig_pwr = float(np.mean(np.abs(rm_res.ref_float) ** 2))
        err_pwr = float(np.mean(np.abs(err_flt) ** 2))
        if sig_pwr == 0.0 and err_pwr == 0.0:
            sqnr_db = float("inf")
            nmse_db = float("-inf")
        elif err_pwr == 0.0:
            sqnr_db = float("inf")
            nmse_db = float("-inf")
        elif sig_pwr == 0.0:
            sqnr_db = float("-inf")
            nmse_db = float("inf")
        else:
            sqnr_db = 10.0 * math.log10(sig_pwr / err_pwr)
            nmse_db = -sqnr_db

        metrics = {
            "label": label,
            "max_lsb_vs_rm": max_lsb_rm,
            "max_lsb_vs_float": flt_max_lsb,
            "max_lsb_vs_float_re": flt_max_lsb_re,
            "max_lsb_vs_float_im": flt_max_lsb_im,
            "sqnr_db": sqnr_db,
            "nmse_db": nmse_db,
            "exp_ovflo_stg_mask": rm_res.ovflo_stg_mask,
            "act_ovflo_stg_mask": act_ovflo_stg_mask,
        }

        if self.log:
            self.log.info(
                f"[SCB] {label}: RM_diff={max_lsb_rm} LSB | "
                f"Float_max={flt_max_lsb:.2f} LSB | NMSE={nmse_db:.2f} dB | "
                f"ovflo_mask(exp={rm_res.ovflo_stg_mask:b}, act={act_ovflo_stg_mask})"
            )

        if max_lsb_rm != 0:
            bad = np.where((diff_re != 0) | (diff_im != 0))[0]
            k0 = int(bad[0])
            raise AssertionError(
                f"[{label}] RM bit-exact mismatch! count={len(bad)}/{self.cfg.fft_point}, "
                f"max_diff={max_lsb_rm} LSB, first at bin={k0}: "
                f"exp=({rm_res.exp_re_int[k0]}, {rm_res.exp_im_int[k0]}), "
                f"act=({act_re[k0]}, {act_im[k0]})"
            )

        if max_float_lsb is not None and flt_max_lsb > max_float_lsb:
            raise AssertionError(
                f"[{label}] Float max LSB error {flt_max_lsb:.3f} > limit {max_float_lsb}"
            )

        if min_sqnr_db is not None and sqnr_db < min_sqnr_db:
            raise AssertionError(
                f"[{label}] SQNR {sqnr_db:.2f} dB < limit {min_sqnr_db} dB"
            )

        if check_ovflo_exact and act_ovflo_stg_mask is not None:
            if act_ovflo_stg_mask != rm_res.ovflo_stg_mask:
                raise AssertionError(
                    f"[{label}] Overflow stage mask mismatch: "
                    f"exp=0b{rm_res.ovflo_stg_mask:0{self.cfg.num_stages}b}, "
                    f"act=0b{act_ovflo_stg_mask:0{self.cfg.num_stages}b}"
                )

        return metrics
