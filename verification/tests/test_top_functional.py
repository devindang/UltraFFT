"""
UltraFFT Dimension 2 & 5 — Top-Level Functional & Parameter Matrix Cocotb Tests
================================================================================
Covers:
  F-SIG-01 : test_all_zero
  F-SIG-02 : test_impulse_offsets
  F-SIG-03 : test_dc_and_nyquist
  F-SIG-04 : test_single_tones
  F-SIG-05 : test_non_integer_tone
  F-SIG-06 : test_linearity_and_conjugate_symmetry
  F-SIG-07 : test_linear_chirp
  F-SIG-08 : test_gaussian_nmse_benchmark
  F-SIG-09 : test_ofdm_qpsk_16qam
  F-SIG-10 : test_two_tone_dynamic_range
  P-MAT-*  : test_param_matrix_check
"""

import os
import sys

import cocotb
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


async def _run_float_frames(bfm, rm, scb, frames_float, scale_sch, labels, **scb_kwargs):
    """Drive one or more back-to-back float frames and verify each against RM + float ref."""
    await bfm.reset(scale_sch=scale_sch)
    packed = [rm.predict_from_float(x, scale_sch=scale_sch) for x in frames_float]

    cap_task = cocotb.start_soon(bfm.capture_frames(len(frames_float)))
    for i, (re_i, im_i, _) in enumerate(packed):
        is_last = i == (len(frames_float) - 1)
        await bfm.drive_frame_int(re_i, im_i, assert_start=True, deassert_after=is_last)

    caps = await cap_task
    results = []
    for cap, (_, _, rm_res), lbl in zip(caps, packed, labels):
        assert cap.continuous, f"[{lbl}] dout_vld dropped mid-frame!"
        m = scb.check_frame(cap.re_int, cap.im_int, rm_res, label=lbl, **scb_kwargs)
        results.append((cap, rm_res, m))
    return results


@cocotb.test()
async def test_all_zero(dut):
    """[F-SIG-01] All-zero input under unscaled and unitary scale -> strictly 0 LSB, 0 overflow."""
    cfg, _, rm, scb, bfm = _setup(dut)
    for scale_val in (0, 1):
        scale_sch = [scale_val] * cfg.num_stages
        res = await _run_float_frames(
            bfm, rm, scb,
            [stim_gen.gen_zeros(cfg)],
            scale_sch=scale_sch,
            labels=[f"F-SIG-01_zeros_scale{scale_val}"],
            act_ovflo_stg_mask=0,
        )
        cap = res[0][0]
        assert np.all(cap.re_int == 0) and np.all(cap.im_int == 0), "Non-zero output for zero input!"
        assert not bfm.any_ovflo_sticky, "Unexpected overflow on zero input!"


@cocotb.test()
async def test_impulse_offsets(dut):
    """[F-SIG-02] Unit impulse at n=0 and offsets spanning all 4 lanes and RAM boundaries."""
    cfg, _, rm, scb, bfm = _setup(dut)
    n = cfg.fft_point
    offsets = sorted(set([0, 1, 2, 3, 4, max(1, n // 4 - 1), n // 2, n - 1]))
    frames = [stim_gen.gen_impulse(cfg, offset=o, amp=1.0) for o in offsets]
    labels = [f"F-SIG-02_impulse_n{o}" for o in offsets]
    await _run_float_frames(
        bfm, rm, scb, frames,
        scale_sch=[0] * cfg.num_stages,
        labels=labels,
        max_float_lsb=2.0,
    )


@cocotb.test()
async def test_dc_and_nyquist(dut):
    """[F-SIG-03] DC (+1,-1,+7.5,-8.0) and Nyquist (-1)^n with full 1/N conservative scaling."""
    cfg, _, rm, scb, bfm = _setup(dut)
    scale_sch = [2] * cfg.num_stages
    frames = [
        stim_gen.gen_dc(cfg, +1.0),
        stim_gen.gen_dc(cfg, -1.0),
        stim_gen.gen_dc(cfg, +7.5),
        stim_gen.gen_dc(cfg, -8.0),
        stim_gen.gen_nyquist(cfg, +1.0),
    ]
    labels = ["DC_+1", "DC_-1", "DC_+7.5", "DC_-8.0", "Nyquist_+1"]
    await _run_float_frames(bfm, rm, scb, frames, scale_sch=scale_sch, labels=labels, max_float_lsb=2.0)
    assert not bfm.any_ovflo_sticky, "Conservative [2]*M scaling should never overflow!"


@cocotb.test()
async def test_single_tones(dut):
    """[F-SIG-04] Single complex exponentials spanning all lanes, quadrants, and prime bins."""
    cfg, _, rm, scb, bfm = _setup(dut)
    n = cfg.fft_point
    bins = sorted(set([1, 2, 3, 7 % n, n // 4, n // 2 - 1, (3 * n) // 4, n - 1]))
    frames = [stim_gen.gen_single_tone(cfg, k0, amp=1.0) for k0 in bins]
    labels = [f"F-SIG-04_tone_k{k0}" for k0 in bins]
    results = await _run_float_frames(
        bfm, rm, scb, frames,
        scale_sch=[2] * cfg.num_stages,
        labels=labels,
        max_float_lsb=3.0,
    )
    for k0, (cap, _, _) in zip(bins, results):
        mag = np.abs((cap.re_int + 1j * cap.im_int) / cfg.scale)
        peak_bin = int(np.argmax(mag))
        assert peak_bin == k0, f"Peak at {peak_bin}, expected {k0}"


@cocotb.test()
async def test_non_integer_tone(dut):
    """[F-SIG-05] Non-integer bin tone verifying Dirichlet sinc spectral leakage."""
    cfg, _, rm, scb, bfm = _setup(dut)
    k0 = max(3, cfg.fft_point // 8) + 0.37
    await _run_float_frames(
        bfm, rm, scb,
        [stim_gen.gen_single_tone(cfg, k0, amp=0.25)],
        scale_sch=[1] * cfg.num_stages,
        labels=["F-SIG-05_non_int_tone"],
        max_float_lsb=4.5,
    )


@cocotb.test()
async def test_linearity_and_conjugate_symmetry(dut):
    """[F-SIG-06] Verify linear superposition and Hermitian symmetry for real input."""
    cfg, _, rm, scb, bfm = _setup(dut)
    scale_sch = [1] * cfg.num_stages
    x1 = stim_gen.gen_gaussian(cfg, seed=11, std=0.8)
    x2 = stim_gen.gen_gaussian(cfg, seed=22, std=0.8)
    x_sum = 0.5 * x1 + 0.5 * x2
    x_real = stim_gen.gen_real_random(cfg, seed=33, std=0.8)

    res = await _run_float_frames(
        bfm, rm, scb,
        [x1, x2, x_sum, x_real],
        scale_sch=scale_sch,
        labels=["Lin_x1", "Lin_x2", "Lin_0.5(x1+x2)", "Hermitian_real"],
        max_float_lsb=4.5,
    )
    y1 = (res[0][0].re_int + 1j * res[0][0].im_int) / cfg.scale
    y2 = (res[1][0].re_int + 1j * res[1][0].im_int) / cfg.scale
    ys = (res[2][0].re_int + 1j * res[2][0].im_int) / cfg.scale
    yr = (res[3][0].re_int + 1j * res[3][0].im_int) / cfg.scale

    lin_err_lsb = float(np.max(np.abs(ys - 0.5 * (y1 + y2))) * cfg.scale)
    assert lin_err_lsb < 6.0, f"Linearity error too large: {lin_err_lsb:.2f} LSB"

    # Real input Hermitian symmetry: X[N-k] ~= conj(X[k]) for k = 1..N-1
    sym_err_lsb = float(np.max(np.abs(yr[1:][::-1] - np.conj(yr[1:]))) * cfg.scale)
    assert sym_err_lsb < 6.0, f"Conjugate symmetry error too large: {sym_err_lsb:.2f} LSB"


@cocotb.test()
async def test_linear_chirp(dut):
    """[F-SIG-07] Full-band linear FM chirp exercising all twiddle paths."""
    cfg, _, rm, scb, bfm = _setup(dut)
    await _run_float_frames(
        bfm, rm, scb,
        [stim_gen.gen_chirp(cfg, amp=0.8)],
        scale_sch=[1] * cfg.num_stages,
        labels=["F-SIG-07_chirp"],
        max_float_lsb=4.5,
    )


@cocotb.test()
async def test_gaussian_nmse_benchmark(dut):
    """[F-SIG-08] Thesis Sec 5.3.3 benchmark: 2-frame complex Gaussian N(0,1)+jN(0,1)."""
    cfg, _, rm, scb, bfm = _setup(dut)
    f0 = stim_gen.gen_gaussian(cfg, seed=0, std=1.0)
    f1 = stim_gen.gen_gaussian(cfg, seed=1, std=1.0)
    res = await _run_float_frames(
        bfm, rm, scb,
        [f0, f1],
        scale_sch=[1] * cfg.num_stages,
        labels=["F-SIG-08_gauss_f0", "F-SIG-08_gauss_f1"],
        max_float_lsb=4.5,
    )
    # Combined 2-frame NMSE (matches verify_fft16384_rdm.m)
    ys = np.concatenate([(r[0].re_int + 1j * r[0].im_int) / cfg.scale for r in res])
    yf = np.concatenate([r[1].ref_float for r in res])
    nmse_db = 10.0 * np.log10(np.mean(np.abs(ys - yf) ** 2) / np.mean(np.abs(yf) ** 2))
    dut._log.info(f"[F-SIG-08] Combined 2-frame NMSE = {nmse_db:.3f} dB")
    if cfg.data_width >= 16 and cfg.tw_width >= 16:
        assert nmse_db <= -72.0, f"NMSE {nmse_db:.3f} dB worse than -72.0 dB benchmark!"


@cocotb.test()
async def test_ofdm_qpsk_16qam(dut):
    """[F-SIG-09] Back-to-back OFDM symbols (QPSK + 16QAM) with unitary scaling."""
    cfg, _, rm, scb, bfm = _setup(dut)
    n_sc_qpsk = min(3072, (cfg.fft_point * 3) // 16)
    n_sc_qam = min(1200, cfg.fft_point // 8)
    _, td0 = stim_gen.gen_ofdm(cfg, n_active=n_sc_qpsk, modulation="QPSK", seed=42, target_peak=1.0)
    _, td1 = stim_gen.gen_ofdm(cfg, n_active=n_sc_qam, modulation="16QAM", seed=123, target_peak=1.0)
    await _run_float_frames(
        bfm, rm, scb,
        [td0, td1],
        scale_sch=[1] * cfg.num_stages,
        labels=["F-SIG-09_OFDM_QPSK", "F-SIG-09_OFDM_16QAM"],
        max_float_lsb=4.5,
        min_sqnr_db=55.0 if cfg.data_width >= 16 else None,
    )
    assert not bfm.any_ovflo_sticky, "Unexpected overflow during normalized OFDM test!"


@cocotb.test()
async def test_two_tone_dynamic_range(dut):
    """[F-SIG-10] Strong + weak (-60 dB) two-tone dynamic range spectrum detection test."""
    cfg, _, rm, scb, bfm = _setup(dut)
    k_strong = max(4, cfg.fft_point // 16)
    k_weak = max(8, (cfg.fft_point * 5) // 16)
    x = stim_gen.gen_two_tone(cfg, k_strong, k_weak, amp_strong=1.5, amp_weak=2.0 ** -9, noise_std=0.0)
    res = await _run_float_frames(
        bfm, rm, scb,
        [x],
        scale_sch=[1] * cfg.num_stages,
        labels=["F-SIG-10_two_tone_DR"],
        max_float_lsb=4.5,
    )
    mag = np.abs((res[0][0].re_int + 1j * res[0][0].im_int) / cfg.scale)
    weak_pwr = mag[k_weak] ** 2
    # Median noise floor excluding the 2 tone bins
    mask = np.ones(cfg.fft_point, dtype=bool)
    mask[[k_strong, k_weak]] = False
    noise_med = float(np.median(mag[mask] ** 2)) + 1e-18
    weak_snr_db = 10.0 * np.log10(weak_pwr / noise_med)
    dut._log.info(f"[F-SIG-10] Weak tone bin={k_weak} SNR over median floor = {weak_snr_db:.2f} dB")
    assert weak_snr_db > 15.0, f"Weak tone buried in quantization floor (SNR={weak_snr_db:.2f} dB)"


@cocotb.test()
async def test_param_matrix_check(dut):
    """[P-MAT-01..07] Generic parameter-matrix check: latency + 2 back-to-back frames 0-LSB."""
    cfg, en_rev, rm, scb, bfm = _setup(dut)
    scale_sch = [1] * cfg.num_stages
    await bfm.reset(scale_sch=scale_sch)

    f0 = stim_gen.gen_gaussian(cfg, seed=77, std=0.8)
    f1 = stim_gen.gen_chirp(cfg, amp=0.7)
    re0, im0, rm0 = rm.predict_from_float(f0, scale_sch=scale_sch, apply_rev=en_rev)
    re1, im1, rm1 = rm.predict_from_float(f1, scale_sch=scale_sch, apply_rev=en_rev)

    cap_task = cocotb.start_soon(bfm.capture_frames(2))
    c0_in = await bfm.drive_frame_int(re0, im0, assert_start=True, deassert_after=False)
    await bfm.drive_frame_int(re1, im1, assert_start=True, deassert_after=True)
    caps = await cap_task

    exp_lat = compute_expected_latency(cfg.fft_point, enable_bit_rev=en_rev)
    act_lat = caps[0].start_cycle - c0_in
    assert act_lat == exp_lat, f"Latency mismatch: exp={exp_lat}, act={act_lat}"
    assert caps[1].start_cycle - caps[0].start_cycle == cfg.bank_depth

    tag = f"N{cfg.fft_point}_D{cfg.data_width}_T{cfg.tw_width}_{cfg.round_mode}_rev{int(en_rev)}"
    scb.check_frame(caps[0].re_int, caps[0].im_int, rm0, label=f"{tag}_f0")
    scb.check_frame(caps[1].re_int, caps[1].im_int, rm1, label=f"{tag}_f1")
    dut._log.info(f"[PASS] P-MAT {tag}: latency={act_lat}, 2 frames 0-LSB matched")
