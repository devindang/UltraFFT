"""
UltraFFT Dimension 1 — Unit-Level Cocotb Tests
===============================================
Covers:
  U-TW-01  : test_tw_rom_all_quadrants        (TOPLEVEL=ultra_fft_tw_rom)
  U-BTF-01 : test_btf_matrix_and_random       (TOPLEVEL=ultra_fft_btf)
  U-BTF-02 : test_btf_convergent_ties         (TOPLEVEL=ultra_fft_btf)
  U-BTF-03 : test_btf_independent_saturation  (TOPLEVEL=ultra_fft_btf)
  U-COM-01 : test_commutator_conflict_free    (TOPLEVEL=ultra_fft_commutator)
  U-REV-01 : test_bit_rev_streaming           (TOPLEVEL=ultra_fft_bit_rev)
"""

import os
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge
import numpy as np

_VERIF_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _VERIF_DIR not in sys.path:
    sys.path.insert(0, _VERIF_DIR)

from env.fft_ref import FFTReferenceModel, load_env_config
from ultra_fft import (
    TwiddleROM,
    _commute_array,
    _compute_addresses,
    _reorder_sign,
    fft_rev,
    round_and_sat_int,
)


def _pack_cplx(re: int, im: int, width: int) -> int:
    mask = (1 << width) - 1
    return ((int(im) & mask) << width) | (int(re) & mask)


def _unpack_cplx(word: int, width: int) -> tuple[int, int]:
    mask = (1 << width) - 1
    sign_bit = 1 << (width - 1)
    full = 1 << width
    ru = word & mask
    iu = (word >> width) & mask
    rs = ru - full if (ru & sign_bit) else ru
    is_ = iu - full if (iu & sign_bit) else iu
    return rs, is_


# =====================================================================
# U-TW-01: Twiddle ROM full-address & quadrant reconstruction
# =====================================================================
@cocotb.test()
async def test_tw_rom_all_quadrants(dut):
    """[U-TW-01] Exhaustively sweep 0..N-1 addresses and compare 0-LSB against TwiddleROM."""
    cfg, _ = load_env_config()
    tw_rom = TwiddleROM(cfg)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())

    dut.rst.value = 1
    dut.full_addr.value = 0
    dut.in_valid.value = 0
    await ClockCycles(dut.clk, 4)
    dut.rst.value = 0
    await RisingEdge(dut.clk)

    addrs = np.arange(cfg.fft_point, dtype=np.int64)
    exp_re, exp_im = tw_rom.lookup_vec(addrs, fixed_point=True)

    # Verify cardinal quadrant boundary points explicitly in RM
    q = cfg.fft_point // 4
    s = cfg.tw_scale
    assert (exp_re[0], exp_im[0]) == (s, 0)
    assert (exp_re[q], exp_im[q]) == (0, -s)
    assert (exp_re[2 * q], exp_im[2 * q]) == (-s, 0)
    assert (exp_re[3 * q], exp_im[3 * q]) == (0, s)

    captured = []

    async def monitor():
        while len(captured) < cfg.fft_point:
            await RisingEdge(dut.clk)
            if int(dut.out_valid.value) == 1:
                captured.append(_unpack_cplx(int(dut.dout_flat.value), cfg.tw_width))

    mon_task = cocotb.start_soon(monitor())

    for a in range(cfg.fft_point):
        await RisingEdge(dut.clk)
        dut.full_addr.value = a
        dut.in_valid.value = 1
    await RisingEdge(dut.clk)
    dut.in_valid.value = 0

    await mon_task

    for a, (ar, ai) in enumerate(captured):
        assert ar == int(exp_re[a]) and ai == int(exp_im[a]), (
            f"U-TW-01 mismatch at addr={a}: exp=({exp_re[a]},{exp_im[a]}), act=({ar},{ai})"
        )
    dut._log.info(f"[PASS] U-TW-01: all {cfg.fft_point} twiddle entries matched 0 LSB")


# =====================================================================
# Helper for Butterfly Unit Tests
# =====================================================================
def _btf_rm_single(d_re, d_im, tw_re, tw_im, scale, cfg):
    r1, r2, r3, r4 = [int(x) for x in d_re]
    i1, i2, i3, i4 = [int(x) for x in d_im]
    a1r, a1i = r1 + r2 + r3 + r4, i1 + i2 + i3 + i4
    a2r, a2i = r1 + i2 - r3 - i4, i1 - r2 - i3 + r4
    a3r, a3i = r1 - r2 + r3 - r4, i1 - i2 + i3 - i4
    a4r, a4i = r1 - i2 - r3 + i4, i1 + r2 - i3 - r4

    m2r, m2i = a2r * tw_re[0] - a2i * tw_im[0], a2r * tw_im[0] + a2i * tw_re[0]
    m3r, m3i = a3r * tw_re[1] - a3i * tw_im[1], a3r * tw_im[1] + a3i * tw_re[1]
    m4r, m4i = a4r * tw_re[2] - a4i * tw_im[2], a4r * tw_im[2] + a4i * tw_re[2]

    sh_add = int(scale)
    sh_mul = cfg.tw_frac + int(scale)

    raw_vals = [
        (a1r, sh_add), (a1i, sh_add),
        (m2r, sh_mul), (m2i, sh_mul),
        (m3r, sh_mul), (m3i, sh_mul),
        (m4r, sh_mul), (m4i, sh_mul),
    ]
    out_re, out_im = [], []
    ovflo = False
    for idx in range(0, 8, 2):
        vr, sr = raw_vals[idx]
        vi, si = raw_vals[idx + 1]
        qr = int(round_and_sat_int(np.array([vr]), sr, cfg)[0])
        qi = int(round_and_sat_int(np.array([vi]), si, cfg)[0])
        # Check whether saturation actually occurred
        unclamped_r = int(np.array([vr], dtype=np.int64)[0] >> sr) if cfg.round_mode == "TRUNCATE" else None
        out_re.append(qr)
        out_im.append(qi)
        # Re-evaluate exact overflow via ReferenceModel helper
        rm_tmp = FFTReferenceModel(cfg)
        _, fr = rm_tmp._round_and_sat_with_ovflo(np.array([vr]), sr)
        _, fi = rm_tmp._round_and_sat_with_ovflo(np.array([vi]), si)
        ovflo = ovflo or fr or fi
    return out_re, out_im, ovflo


async def _run_btf_vectors(dut, vectors, cfg):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst.value = 1
    dut.i_vld.value = 0
    dut.i_start.value = 0
    dut.iv_scale.value = 0
    for sig in (dut.iv_din1, dut.iv_din2, dut.iv_din3, dut.iv_din4, dut.iv_tw2, dut.iv_tw3, dut.iv_tw4):
        sig.value = 0
    await ClockCycles(dut.clk, 4)
    dut.rst.value = 0
    await RisingEdge(dut.clk)

    captured = []

    async def monitor():
        while len(captured) < len(vectors):
            await RisingEdge(dut.clk)
            if int(dut.o_vld.value) == 1:
                outs = [
                    _unpack_cplx(int(dut.ov_dout1.value), cfg.data_width),
                    _unpack_cplx(int(dut.ov_dout2.value), cfg.data_width),
                    _unpack_cplx(int(dut.ov_dout3.value), cfg.data_width),
                    _unpack_cplx(int(dut.ov_dout4.value), cfg.data_width),
                ]
                captured.append((outs, int(dut.o_start.value), int(dut.o_ovflo.value)))

    mon = cocotb.start_soon(monitor())

    for k, (d_re, d_im, tw_re, tw_im, scale, start_flag) in enumerate(vectors):
        await RisingEdge(dut.clk)
        dut.i_vld.value = 1
        dut.i_start.value = start_flag
        dut.iv_scale.value = scale
        dut.iv_din1.value = _pack_cplx(d_re[0], d_im[0], cfg.data_width)
        dut.iv_din2.value = _pack_cplx(d_re[1], d_im[1], cfg.data_width)
        dut.iv_din3.value = _pack_cplx(d_re[2], d_im[2], cfg.data_width)
        dut.iv_din4.value = _pack_cplx(d_re[3], d_im[3], cfg.data_width)
        dut.iv_tw2.value = _pack_cplx(tw_re[0], tw_im[0], cfg.tw_width)
        dut.iv_tw3.value = _pack_cplx(tw_re[1], tw_im[1], cfg.tw_width)
        dut.iv_tw4.value = _pack_cplx(tw_re[2], tw_im[2], cfg.tw_width)

    await RisingEdge(dut.clk)
    dut.i_vld.value = 0
    dut.i_start.value = 0
    await mon

    for idx, (vec, (act_outs, act_start, act_ovf)) in enumerate(zip(vectors, captured)):
        d_re, d_im, tw_re, tw_im, scale, start_flag = vec
        exp_re, exp_im, exp_ovf = _btf_rm_single(d_re, d_im, tw_re, tw_im, scale, cfg)
        assert act_start == start_flag, f"vec {idx}: o_start mismatch exp={start_flag} act={act_start}"
        assert bool(act_ovf) == exp_ovf, f"vec {idx}: o_ovflo mismatch exp={exp_ovf} act={act_ovf}"
        for l in range(4):
            assert act_outs[l] == (exp_re[l], exp_im[l]), (
                f"vec {idx} lane {l}: exp=({exp_re[l]},{exp_im[l]}), act={act_outs[l]}"
            )


# =====================================================================
# U-BTF-01: Identity matrix + random butterfly test
# =====================================================================
@cocotb.test()
async def test_btf_matrix_and_random(dut):
    """[U-BTF-01] Verify 0.25*I4 identity matrix + 200 random vectors across all scales."""
    cfg, _ = load_env_config()
    tw_rom = TwiddleROM(cfg)
    rng = np.random.default_rng(101)
    q_amp = max(1, cfg.max_val // 8)
    vectors = []

    # 4 identity matrix columns (mirrors verify_btf_r4.m)
    for col in range(4):
        d_re = [q_amp if r == col else 0 for r in range(4)]
        d_im = [0, 0, 0, 0]
        a = (col + 1) * (cfg.fft_point // 16)
        tw_r, tw_i = tw_rom.lookup_vec(np.array([a, 2 * a, 3 * a]), fixed_point=True)
        vectors.append((d_re, d_im, tw_r.tolist(), tw_i.tolist(), 0, 1 if col == 0 else 0))

    # 200 random vectors across scale=0..3
    for i in range(200):
        d_re = rng.integers(cfg.min_val // 4, cfg.max_val // 4, size=4).tolist()
        d_im = rng.integers(cfg.min_val // 4, cfg.max_val // 4, size=4).tolist()
        a = int(rng.integers(0, cfg.fft_point))
        tw_r, tw_i = tw_rom.lookup_vec(np.array([a, 2 * a, 3 * a]), fixed_point=True)
        vectors.append((d_re, d_im, tw_r.tolist(), tw_i.tolist(), i % 4, 0))

    await _run_btf_vectors(dut, vectors, cfg)
    dut._log.info(f"[PASS] U-BTF-01: {len(vectors)} butterfly vectors matched 0 LSB")


# =====================================================================
# U-BTF-02: Exact .5 tie-breaking convergent rounding
# =====================================================================
@cocotb.test()
async def test_btf_convergent_ties(dut):
    """[U-BTF-02] Test exact +/-0.5, +/-1.5, +/-2.5, +/-3.5 LSB tie points for scale=1,2,3."""
    cfg, _ = load_env_config()
    s = cfg.tw_scale
    vectors = []
    # Construct exact odd/even half-integers in add1 (via lane 0 alone) and mul2/3/4 (tw = +1)
    for scale in (1, 2, 3):
        half = 1 << (scale - 1)
        for mult in (-7, -5, -3, -1, 1, 3, 5, 7):
            val = mult * half
            vectors.append(([val, 0, 0, 0], [-val, 0, 0, 0], [s, s, s], [0, 0, 0], scale, 0))
    await _run_btf_vectors(dut, vectors, cfg)
    dut._log.info(f"[PASS] U-BTF-02: {len(vectors)} exact-half tie vectors matched 0 LSB")


# =====================================================================
# U-BTF-03: Independent 8-channel +/- saturation & overflow isolation
# =====================================================================
@cocotb.test()
async def test_btf_independent_saturation(dut):
    """[U-BTF-03] Trigger positive & negative saturation independently per lane Re/Im."""
    cfg, _ = load_env_config()
    s = cfg.tw_scale
    hi = cfg.max_val // 2
    lo = cfg.min_val // 2
    vectors = [
        # Lane 0 Re +ovflo, Im clean
        ([hi, hi, hi, 0], [10, 0, 0, 0], [s, s, s], [0, 0, 0], 0, 1),
        # Lane 0 Im -ovflo, Re clean
        ([10, 0, 0, 0], [lo, lo, lo, 0], [s, s, s], [0, 0, 0], 0, 0),
        # Lane 2 (add3 = d1-d2+d3-d4) Re +ovflo while Lane 0 cancels to 0
        ([hi, -hi, hi, -hi], [0, 0, 0, 0], [s, s, s], [0, 0, 0], 0, 0),
        # Lane 1 (add2) & Lane 3 (add4) with 90-degree twiddle & -32768 extremes
        ([cfg.min_val, cfg.min_val, cfg.min_val, cfg.min_val], [0, 0, 0, 0], [0, -s, 0], [-s, 0, s], 0, 0),
        # Same extremes with scale=2 (must NOT overflow)
        ([cfg.min_val, cfg.min_val, cfg.min_val, cfg.min_val], [cfg.min_val, cfg.min_val, cfg.min_val, cfg.min_val], [s, s, s], [0, 0, 0], 2, 0),
    ]
    await _run_btf_vectors(dut, vectors, cfg)
    dut._log.info("[PASS] U-BTF-03: all independent saturation & overflow checks passed")


# =====================================================================
# U-COM-01: Commutator conflict-free mapping & ping-pong 3-frame streaming
# =====================================================================
@cocotb.test()
async def test_commutator_conflict_free(dut):
    """[U-COM-01] Stream 3 unique-ID frames back-to-back through ultra_fft_commutator."""
    cfg, _ = load_env_config()
    stage = int(os.environ.get("ULTRAFFT_STAGE", "0"))
    rm = FFTReferenceModel(cfg)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())

    dut.rst.value = 1
    dut.din_flat.value = 0
    dut.din_vld.value = 0
    dut.din_start.value = 0
    await ClockCycles(dut.clk, 4)
    dut.rst.value = 0
    await RisingEdge(dut.clk)

    n_frames = 3
    sign = _reorder_sign(cfg)
    wr_a = _compute_addresses(stage, cfg, mode="write")
    rd_a = _compute_addresses(stage, cfg, mode="read")

    frames_re, frames_im, exp_re_list, exp_im_list = [], [], [], []
    for f in range(n_frames):
        idx = np.arange(cfg.fft_point, dtype=np.int64)
        re = ((idx + 1) & 0x3FFF).reshape((4, cfg.bank_depth), order="F")
        im = np.full((4, cfg.bank_depth), (f + 1) * 100, dtype=np.int64)
        frames_re.append(re)
        frames_im.append(im)
        exp_re_list.append(_commute_array(re, wr_a, rd_a, sign))
        exp_im_list.append(_commute_array(im, wr_a, rd_a, sign))

    captured = []

    async def monitor():
        while len(captured) < n_frames * cfg.bank_depth:
            await RisingEdge(dut.clk)
            if int(dut.rd_vld.value) == 1:
                r4, i4 = rm.unpack_lanes_int(int(dut.rd_data_flat.value))
                captured.append((r4, i4, int(dut.rd_start.value), int(dut.rd_cnt.value)))

    mon = cocotb.start_soon(monitor())

    for f in range(n_frames):
        for cyc in range(cfg.bank_depth):
            await RisingEdge(dut.clk)
            dut.din_flat.value = rm.pack_lanes_int(frames_re[f][:, cyc], frames_im[f][:, cyc])
            dut.din_vld.value = 1
            dut.din_start.value = 1 if cyc == 0 else 0
    await RisingEdge(dut.clk)
    dut.din_vld.value = 0
    dut.din_start.value = 0

    await mon

    for f in range(n_frames):
        for cyc in range(cfg.bank_depth):
            r4, i4, st, cnt = captured[f * cfg.bank_depth + cyc]
            assert st == (1 if cyc == 0 else 0), f"Frame {f} cyc {cyc}: rd_start={st}"
            assert cnt == cyc, f"Frame {f} cyc {cyc}: rd_cnt={cnt} != {cyc}"
            assert np.array_equal(r4, exp_re_list[f][:, cyc]), f"Frame {f} cyc {cyc}: Re mismatch"
            assert np.array_equal(i4, exp_im_list[f][:, cyc]), f"Frame {f} cyc {cyc}: Im mismatch"

    dut._log.info(f"[PASS] U-COM-01 (STAGE={stage}): {n_frames} back-to-back frames matched 0 LSB")


# =====================================================================
# U-REV-01: Bit-Reverse streaming & exact digit-reversal order
# =====================================================================
@cocotb.test()
async def test_bit_rev_streaming(dut):
    """[U-REV-01] Stream 3 unique-ID frames back-to-back through ultra_fft_bit_rev."""
    cfg, _ = load_env_config()
    rm = FFTReferenceModel(cfg)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())

    dut.rst.value = 1
    dut.din_flat.value = 0
    dut.din_vld.value = 0
    dut.din_start.value = 0
    await ClockCycles(dut.clk, 4)
    dut.rst.value = 0
    await RisingEdge(dut.clk)

    n_frames = 3
    frames_re, frames_im, exp_list = [], [], []
    for f in range(n_frames):
        idx = np.arange(cfg.fft_point, dtype=np.int64)
        re = ((idx + 1) & 0x3FFF).reshape((4, cfg.bank_depth), order="F")
        im = np.full((4, cfg.bank_depth), (f + 1) * 100, dtype=np.int64)
        frames_re.append(re)
        frames_im.append(im)
        exp_list.append(fft_rev((re, im), cfg, fixed_point=True))

    captured = []

    async def monitor():
        while len(captured) < n_frames * cfg.bank_depth:
            await RisingEdge(dut.clk)
            if int(dut.dout_vld.value) == 1:
                r4, i4 = rm.unpack_lanes_int(int(dut.dout_flat.value))
                captured.append((r4, i4, int(dut.dout_start.value)))

    mon = cocotb.start_soon(monitor())

    for f in range(n_frames):
        for cyc in range(cfg.bank_depth):
            await RisingEdge(dut.clk)
            dut.din_flat.value = rm.pack_lanes_int(frames_re[f][:, cyc], frames_im[f][:, cyc])
            dut.din_vld.value = 1
            dut.din_start.value = 1 if cyc == 0 else 0
    await RisingEdge(dut.clk)
    dut.din_vld.value = 0
    dut.din_start.value = 0

    await mon

    for f in range(n_frames):
        exp_re, exp_im = exp_list[f]
        for cyc in range(cfg.bank_depth):
            r4, i4, st = captured[f * cfg.bank_depth + cyc]
            assert st == (1 if cyc == 0 else 0), f"Frame {f} cyc {cyc}: dout_start={st}"
            assert np.array_equal(r4, exp_re[:, cyc]), f"Frame {f} cyc {cyc}: Re mismatch"
            assert np.array_equal(i4, exp_im[:, cyc]), f"Frame {f} cyc {cyc}: Im mismatch"

    dut._log.info(f"[PASS] U-REV-01: {n_frames} back-to-back bit-rev frames matched 0 LSB")
