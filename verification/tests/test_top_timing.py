"""
UltraFFT Dimension 4 — Timing, Control Flow, Reset & Ping-Pong Cocotb Tests
===========================================================================
Covers:
  T-STR-01 : test_single_frame_exact_latency
  T-STR-02 : test_five_frames_back_to_back
  T-STR-03 : test_din_start_auto_wrap
  T-STR-04 : test_variable_interframe_gaps
  T-RST-01 : test_mid_frame_reset_recovery
  T-CFG-01 : test_dynamic_scale_after_drain
  T-BUB-01 : test_early_intraframe_bubbles
"""

import os
import sys

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
import numpy as np

_VERIF_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _VERIF_DIR not in sys.path:
    sys.path.insert(0, _VERIF_DIR)

from env.bfm import UltraFFTBFM
from env.fft_ref import FFTReferenceModel, FFTScoreboard, compute_expected_latency, load_env_config
from env import stim_gen


def _setup(dut):
    cfg, en_rev = load_env_config()
    rm = FFTReferenceModel(cfg, enable_bit_rev=en_rev)
    scb = FFTScoreboard(rm, log=dut._log)
    bfm = UltraFFTBFM(dut, rm)
    return cfg, en_rev, rm, scb, bfm


@cocotb.test()
async def test_single_frame_exact_latency(dut):
    """[T-STR-01] Verify exact cycle latency, dout_vld length == N/4, and clean idle tails."""
    cfg, en_rev, rm, scb, bfm = _setup(dut)
    sch = [1] * cfg.num_stages
    await bfm.reset(scale_sch=sch)
    await ClockCycles(dut.clk, 5)

    re_i, im_i, rm_res = rm.predict_from_float(stim_gen.gen_gaussian(cfg, seed=1, std=1.0), scale_sch=sch)
    cap_task = cocotb.start_soon(bfm.capture_frames(1))
    in_start_cyc = await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=True)
    cap = (await cap_task)[0]

    exp_lat = compute_expected_latency(cfg.fft_point, enable_bit_rev=en_rev)
    act_lat = cap.start_cycle - in_start_cyc
    assert act_lat == exp_lat, f"Exact latency mismatch: exp={exp_lat}, act={act_lat}"
    assert cap.continuous, "dout_vld was not continuous across single frame!"
    assert cap.end_cycle - cap.start_cycle == cfg.bank_depth - 1

    # Verify outputs remain cleanly 0 during post-frame idle
    for _ in range(10):
        await RisingEdge(dut.clk)
        assert int(dut.dout_vld.value) == 0, "Unexpected trailing dout_vld=1!"
        assert int(dut.dout_start.value) == 0, "Unexpected trailing dout_start=1!"
        assert int(dut.dout.value) == 0, "Expected dout=0 during idle!"

    scb.check_frame(cap.re_int, cap.im_int, rm_res, label="T-STR-01_single_frame")


@cocotb.test()
async def test_five_frames_back_to_back(dut):
    """[T-STR-02] 5 heterogeneous frames back-to-back with zero gap (full ping-pong cycle)."""
    cfg, _, rm, scb, bfm = _setup(dut)
    sch = [1] * cfg.num_stages
    await bfm.reset(scale_sch=sch)

    _, ofdm_q = stim_gen.gen_ofdm(cfg, max(8, cfg.fft_point // 8), "QPSK", seed=10)
    _, ofdm_m = stim_gen.gen_ofdm(cfg, max(8, cfg.fft_point // 16), "16QAM", seed=20)
    frames = [
        stim_gen.gen_impulse(cfg, offset=3, amp=1.0),
        stim_gen.gen_single_tone(cfg, max(1, cfg.fft_point // 8), amp=0.5),
        ofdm_q,
        ofdm_m,
        stim_gen.gen_gaussian(cfg, seed=30, std=1.0),
    ]
    labels = ["F0_impulse", "F1_tone", "F2_QPSK", "F3_16QAM", "F4_gauss"]
    packed = [rm.predict_from_float(x, scale_sch=sch) for x in frames]

    cap_task = cocotb.start_soon(bfm.capture_frames(len(frames)))
    for i, (re_i, im_i, _) in enumerate(packed):
        await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=(i == len(frames) - 1))
    caps = await cap_task

    for i, (cap, (_, _, rm_res), lbl) in enumerate(zip(caps, packed, labels)):
        assert cap.continuous, f"{lbl}: dout_vld interrupted!"
        if i > 0:
            spacing = cap.start_cycle - caps[i - 1].start_cycle
            assert spacing == cfg.bank_depth, (
                f"{lbl}: expected back-to-back spacing {cfg.bank_depth}, got {spacing}"
            )
        scb.check_frame(cap.re_int, cap.im_int, rm_res, label=f"T-STR-02_{lbl}")


@cocotb.test()
async def test_din_start_auto_wrap(dut):
    """[T-STR-03] Continuous 3 frames with din_start=[1, 0, 1] -> zero 1-cycle drift."""
    cfg, _, rm, scb, bfm = _setup(dut)
    sch = [1] * cfg.num_stages
    await bfm.reset(scale_sch=sch)

    frames = [stim_gen.gen_gaussian(cfg, seed=40 + i, std=0.9) for i in range(3)]
    start_flags = [True, False, True]
    packed = [rm.predict_from_float(x, scale_sch=sch) for x in frames]

    cap_task = cocotb.start_soon(bfm.capture_frames(3))
    for i, ((re_i, im_i, _), st) in enumerate(zip(packed, start_flags)):
        await bfm.drive_frame_int(re_i, im_i, assert_start=st, deassert_after=(i == 2))
    caps = await cap_task

    for i, (cap, (_, _, rm_res)) in enumerate(zip(caps, packed)):
        if i > 0:
            assert cap.start_cycle - caps[i - 1].start_cycle == cfg.bank_depth
        scb.check_frame(cap.re_int, cap.im_int, rm_res, label=f"T-STR-03_f{i}_start{int(start_flags[i])}")


@cocotb.test()
async def test_variable_interframe_gaps(dut):
    """[T-STR-04] 5 frames separated by gaps of 1, 2, 3, N/8, and N+32 idle cycles."""
    cfg, en_rev, rm, scb, bfm = _setup(dut)
    sch = [1] * cfg.num_stages
    await bfm.reset(scale_sch=sch)

    gaps = [1, 2, 3, max(4, cfg.bank_depth // 2), cfg.bank_depth + 32]
    frames = [stim_gen.gen_gaussian(cfg, seed=60 + i, std=0.9) for i in range(len(gaps) + 1)]
    packed = [rm.predict_from_float(x, scale_sch=sch) for x in frames]
    exp_lat = compute_expected_latency(cfg.fft_point, enable_bit_rev=en_rev)

    cap_task = cocotb.start_soon(bfm.capture_frames(len(frames)))
    in_starts = []
    for i, (re_i, im_i, _) in enumerate(packed):
        c_in = await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=True)
        in_starts.append(c_in)
        if i < len(gaps):
            await ClockCycles(dut.clk, gaps[i])

    caps = await cap_task
    for i, (cap, (_, _, rm_res), c_in) in enumerate(zip(caps, packed, in_starts)):
        assert cap.continuous, f"Frame {i}: dout_vld interrupted!"
        assert cap.start_cycle - c_in == exp_lat, (
            f"Frame {i}: latency mismatch exp={exp_lat}, act={cap.start_cycle - c_in}"
        )
        scb.check_frame(cap.re_int, cap.im_int, rm_res, label=f"T-STR-04_f{i}")


@cocotb.test()
async def test_mid_frame_reset_recovery(dut):
    """[T-RST-01] Assert rst mid-operation (write, overlap-read, bit-rev) then verify clean recovery."""
    cfg, _, rm, scb, bfm = _setup(dut)
    sch = [1] * cfg.num_stages
    dirty_re, dirty_im, _ = rm.predict_from_float(stim_gen.gen_dc(cfg, +5.0), scale_sch=sch)
    clean_re, clean_im, clean_rm = rm.predict_from_float(stim_gen.gen_gaussian(cfg, seed=99, std=1.0), scale_sch=sch)

    # Interrupt at 3 representative points: mid-write, mid-stage-pipeline, mid-bit-rev
    abort_delays = [
        max(2, cfg.bank_depth // 4),
        max(4, cfg.bank_depth + 10),
        max(8, (cfg.bank_depth * 3) // 2 + 20),
    ]

    for idx, delay in enumerate(abort_delays):
        await bfm.reset(scale_sch=sch)
        drv = cocotb.start_soon(bfm.drive_frame_int(dirty_re, dirty_im, assert_start=True, deassert_after=True))
        await ClockCycles(dut.clk, delay)
        drv.kill()

        # Assert synchronous reset for 3 cycles
        dut.rst.value = 1
        dut.din_vld.value = 0
        dut.din_start.value = 0
        dut.din.value = 0
        await ClockCycles(dut.clk, 3)
        assert int(dut.dout_vld.value) == 0, "dout_vld must clear during reset!"
        assert int(dut.dout_start.value) == 0, "dout_start must clear during reset!"
        dut.rst.value = 0
        await ClockCycles(dut.clk, 2)

        # Now send clean frame and verify 0-LSB match
        cap_task = cocotb.start_soon(bfm.capture_frames(1))
        await bfm.drive_frame_int(clean_re, clean_im, assert_start=True, deassert_after=True)
        cap = (await cap_task)[0]
        scb.check_frame(cap.re_int, cap.im_int, clean_rm, label=f"T-RST-01_recover_{idx}_d{delay}")


@cocotb.test()
async def test_dynamic_scale_after_drain(dut):
    """[T-CFG-01] Switch cfg_scale from [1]*M to [2]*M after pipeline drains."""
    cfg, _, rm, scb, bfm = _setup(dut)
    sch1 = [1] * cfg.num_stages
    sch2 = [2] * cfg.num_stages
    x = stim_gen.gen_gaussian(cfg, seed=123, std=1.0)

    await bfm.reset(scale_sch=sch1)
    re1, im1, rm1 = rm.predict_from_float(x, scale_sch=sch1)
    cap1_task = cocotb.start_soon(bfm.capture_frames(1))
    await bfm.drive_frame_int(re1, im1, assert_start=True, deassert_after=True)
    cap1 = (await cap1_task)[0]
    scb.check_frame(cap1.re_int, cap1.im_int, rm1, label="T-CFG-01_scale1")

    # Pipeline is now drained -> switch scale without reset
    await ClockCycles(dut.clk, 5)
    bfm.set_scale(sch2)
    re2, im2, rm2 = rm.predict_from_float(x, scale_sch=sch2)
    cap2_task = cocotb.start_soon(bfm.capture_frames(1))
    await bfm.drive_frame_int(re2, im2, assert_start=True, deassert_after=True)
    cap2 = (await cap2_task)[0]
    scb.check_frame(cap2.re_int, cap2.im_int, rm2, label="T-CFG-01_scale2")


@cocotb.test()
async def test_early_intraframe_bubbles(dut):
    """[T-BUB-01] Insert din_vld=0 bubbles strictly before Stage-0 RD_SIGN read start."""
    cfg, _, rm, scb, bfm = _setup(dut)
    sch = [1] * cfg.num_stages
    await bfm.reset(scale_sch=sch)

    # Stage 0 RD_SIGN is 3*(bank_depth/4); insert bubbles only in the first quarter
    rd_sign_st0 = (3 * cfg.bank_depth) // 4
    bubbles = {b for b in (2, 5, 9) if b < rd_sign_st0 - 4}
    re_i, im_i, rm_res = rm.predict_from_float(stim_gen.gen_gaussian(cfg, seed=88, std=1.0), scale_sch=sch)

    cap_task = cocotb.start_soon(bfm.capture_frames(1))
    await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=True, bubble_cycles=bubbles)
    cap = (await cap_task)[0]
    scb.check_frame(cap.re_int, cap.im_int, rm_res, label="T-BUB-01_early_bubbles")
