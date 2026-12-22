"""
UltraFFT Dimension 3 — Fixed-Point Arithmetic, Scaling & Overflow Cocotb Tests
==============================================================================
Covers:
  A-SCL-01 : test_per_stage_asymmetric_scale
  A-SCL-02 : test_fullscale_extremes
  A-OVF-01 : test_directed_per_stage_overflow
  A-RND-01 : test_rounding_bias_statistics
"""

import os
import sys

import cocotb
import numpy as np

_VERIF_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _VERIF_DIR not in sys.path:
    sys.path.insert(0, _VERIF_DIR)

from env.bfm import UltraFFTBFM
from env.fft_ref import FFTReferenceModel, FFTScoreboard, load_env_config
from env import stim_gen


def _setup(dut):
    cfg, en_rev = load_env_config()
    rm = FFTReferenceModel(cfg, enable_bit_rev=en_rev)
    scb = FFTScoreboard(rm, log=dut._log)
    bfm = UltraFFTBFM(dut, rm)
    return cfg, en_rev, rm, scb, bfm


@cocotb.test()
async def test_per_stage_asymmetric_scale(dut):
    """[A-SCL-01] Verify asymmetric per-stage cfg_scale[2*s +: 2] routing across all stages."""
    cfg, _, rm, scb, bfm = _setup(dut)
    m = cfg.num_stages
    schedules = [
        [2] + [0] * (m - 1),
        [0] * (m - 1) + [2],
        [(s % 3) for s in range(m)],
        [3] + [1 if (s % 2) else 0 for s in range(1, m)],
    ]
    x = stim_gen.gen_gaussian(cfg, seed=55, std=0.4)

    for idx, sch in enumerate(schedules):
        await bfm.reset(scale_sch=sch)
        re_i, im_i, rm_res = rm.predict_from_float(x, scale_sch=sch)
        cap_task = cocotb.start_soon(bfm.capture_frames(1))
        await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=True)
        cap = (await cap_task)[0]
        scb.check_frame(
            cap.re_int, cap.im_int, rm_res,
            label=f"A-SCL-01_sch{idx}_{sch}",
            act_ovflo_stg_mask=bfm.ovflo_stg_sticky,
            check_ovflo_exact=True,
        )


@cocotb.test()
async def test_fullscale_extremes(dut):
    """[A-SCL-02] Test MIN_NEG (-32768) and alternating MAX_POS/MIN_NEG extremes."""
    cfg, _, rm, scb, bfm = _setup(dut)
    for mode in ("all_min", "all_max", "alt_max_min"):
        re_i, im_i = stim_gen.gen_extremes_int(cfg, mode=mode)
        for sc in (2, 1):
            sch = [sc] * cfg.num_stages
            await bfm.reset(scale_sch=sch)
            rm_res = rm.predict_from_int(re_i, im_i, scale_sch=sch)
            cap_task = cocotb.start_soon(bfm.capture_frames(1))
            await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=True)
            cap = (await cap_task)[0]
            scb.check_frame(
                cap.re_int, cap.im_int, rm_res,
                label=f"A-SCL-02_{mode}_sc{sc}",
                act_ovflo_stg_mask=bfm.ovflo_stg_sticky,
                check_ovflo_exact=True,
            )


@cocotb.test()
async def test_directed_per_stage_overflow(dut):
    """[A-OVF-01] Inject DC stimulus causing first saturation at each stage s=0..M-1."""
    cfg, _, rm, scb, bfm = _setup(dut)
    sch = [0] * cfg.num_stages

    for target_s in range(cfg.num_stages):
        re_i, im_i = stim_gen.gen_directed_stage_overflow_dc_int(cfg, target_stage=target_s)
        rm_res = rm.predict_from_int(re_i, im_i, scale_sch=sch)
        # Skip stages unreachable with integer >= 1 (for small DATA_WIDTH & huge N)
        if not (rm_res.ovflo_stg_mask & (1 << target_s)):
            continue

        await bfm.reset(scale_sch=sch)
        cap_task = cocotb.start_soon(bfm.capture_frames(1))
        await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=True)
        cap = (await cap_task)[0]

        scb.check_frame(
            cap.re_int, cap.im_int, rm_res,
            label=f"A-OVF-01_stage{target_s}",
            act_ovflo_stg_mask=bfm.ovflo_stg_sticky,
            check_ovflo_exact=True,
        )
        assert bfm.any_ovflo_sticky, f"Expected sts_ovflo=1 for stage {target_s} overflow!"
        # Verify earlier stages did NOT overflow
        lower_mask = (1 << target_s) - 1
        assert (bfm.ovflo_stg_sticky & lower_mask) == 0, (
            f"Earlier stage overflowed before stage {target_s}: mask={bfm.ovflo_stg_sticky:b}"
        )


@cocotb.test()
async def test_rounding_bias_statistics(dut):
    """[A-RND-01] Measure quantization error mean bias over 4 Gaussian frames vs ROUND_MODE."""
    cfg, _, rm, scb, bfm = _setup(dut)
    sch = [1] * cfg.num_stages
    await bfm.reset(scale_sch=sch)

    n_frames = 4
    frames = [stim_gen.gen_gaussian(cfg, seed=200 + f, std=1.0) for f in range(n_frames)]
    packed = [rm.predict_from_float(x, scale_sch=sch) for x in frames]

    cap_task = cocotb.start_soon(bfm.capture_frames(n_frames))
    for i, (re_i, im_i, _) in enumerate(packed):
        await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=(i == n_frames - 1))
    caps = await cap_task

    errs_re, errs_im = [], []
    for i, (cap, (_, _, rm_res)) in enumerate(zip(caps, packed)):
        scb.check_frame(cap.re_int, cap.im_int, rm_res, label=f"A-RND-01_f{i}")
        act_c = (cap.re_int + 1j * cap.im_int) / cfg.scale
        diff = (act_c - rm_res.ref_float) * cfg.scale
        errs_re.append(np.real(diff))
        errs_im.append(np.imag(diff))

    mean_bias = float(0.5 * (np.mean(errs_re) + np.mean(errs_im)))
    dut._log.info(f"[A-RND-01] ROUND_MODE={cfg.round_mode}, mean error bias = {mean_bias:+.4f} LSB")
    if cfg.round_mode == "CONVERGENT":
        assert abs(mean_bias) < 0.15, f"CONVERGENT rounding unexpectedly biased: {mean_bias:+.4f} LSB"
