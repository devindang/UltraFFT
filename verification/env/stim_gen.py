"""
UltraFFT Deterministic Stimulus Generators
==========================================
Provides deterministic, parameterized stimulus vectors covering every test
dimension in docs/verification/testplan.md.
"""

import numpy as np
from ultra_fft import UltraFFTConfig


def gen_zeros(cfg: UltraFFTConfig) -> np.ndarray:
    return np.zeros(cfg.fft_point, dtype=np.complex128)


def gen_impulse(cfg: UltraFFTConfig, offset: int = 0, amp: float = 1.0) -> np.ndarray:
    x = np.zeros(cfg.fft_point, dtype=np.complex128)
    x[offset % cfg.fft_point] = complex(amp, 0.0)
    return x


def gen_dc(cfg: UltraFFTConfig, amp: complex = 1.0 + 0j) -> np.ndarray:
    return np.full(cfg.fft_point, amp, dtype=np.complex128)


def gen_nyquist(cfg: UltraFFTConfig, amp: float = 1.0) -> np.ndarray:
    n = np.arange(cfg.fft_point)
    return (amp * ((-1.0) ** n)).astype(np.complex128)


def gen_single_tone(cfg: UltraFFTConfig, bin_idx: float, amp: float = 1.0) -> np.ndarray:
    n = np.arange(cfg.fft_point, dtype=np.float64)
    return amp * np.exp(1j * 2.0 * np.pi * bin_idx * n / cfg.fft_point)


def gen_real_random(cfg: UltraFFTConfig, seed: int = 10, std: float = 1.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.standard_normal(cfg.fft_point) * std + 0j


def gen_gaussian(cfg: UltraFFTConfig, seed: int = 0, std: float = 1.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    re = rng.standard_normal(cfg.fft_point) * std
    im = rng.standard_normal(cfg.fft_point) * std
    return re + 1j * im


def gen_chirp(cfg: UltraFFTConfig, amp: float = 0.8) -> np.ndarray:
    n = np.arange(cfg.fft_point, dtype=np.float64)
    return amp * np.exp(1j * np.pi * (n ** 2) / cfg.fft_point)


def gen_ofdm(
    cfg: UltraFFTConfig,
    n_active: int,
    modulation: str = "QPSK",
    seed: int = 42,
    target_peak: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate DC-centered OFDM symbol normalized to target_peak."""
    rng = np.random.default_rng(seed)
    n_active = min(n_active, cfg.fft_point - 2)
    n_active = (n_active // 2) * 2

    if modulation == "QPSK":
        bits = rng.integers(0, 4, size=n_active)
        tx = np.exp(1j * (bits * np.pi / 2.0 + np.pi / 4.0))
    elif modulation == "16QAM":
        bi = rng.integers(0, 4, size=n_active)
        bq = rng.integers(0, 4, size=n_active)
        tx = ((2 * bi - 3) + 1j * (2 * bq - 3)) / np.sqrt(10.0)
    elif modulation == "64QAM":
        bi = rng.integers(0, 8, size=n_active)
        bq = rng.integers(0, 8, size=n_active)
        tx = ((2 * bi - 7) + 1j * (2 * bq - 7)) / np.sqrt(42.0)
    else:
        raise ValueError(f"Unsupported modulation: {modulation}")

    sc_map = np.zeros(cfg.fft_point, dtype=np.complex128)
    half = n_active // 2
    sc_map[1 : half + 1] = tx[:half]
    sc_map[cfg.fft_point - half :] = tx[half:]

    td = np.fft.ifft(sc_map) * np.sqrt(cfg.fft_point)
    peak = float(np.max(np.abs(td)))
    gain = target_peak / peak if peak > 0 else 1.0
    return sc_map * gain, td * gain


def gen_two_tone(
    cfg: UltraFFTConfig,
    bin_strong: int,
    bin_weak: int,
    amp_strong: float = 2.0,
    amp_weak: float = 2.0 ** -9,
    noise_std: float = 1e-4,
    seed: int = 7,
) -> np.ndarray:
    x = gen_single_tone(cfg, bin_strong, amp_strong) + gen_single_tone(cfg, bin_weak, amp_weak)
    if noise_std > 0:
        x = x + gen_gaussian(cfg, seed=seed, std=noise_std)
    return x


def gen_extremes_int(cfg: UltraFFTConfig, mode: str = "all_min") -> tuple[np.ndarray, np.ndarray]:
    """Generate integer extreme boundary patterns (all MIN_NEG or alternating MAX_POS/MIN_NEG)."""
    n = cfg.fft_point
    if mode == "all_min":
        re = np.full(n, cfg.min_val, dtype=np.int64)
        im = np.full(n, cfg.min_val, dtype=np.int64)
    elif mode == "all_max":
        re = np.full(n, cfg.max_val, dtype=np.int64)
        im = np.full(n, cfg.max_val, dtype=np.int64)
    elif mode == "alt_max_min":
        idx = np.arange(n)
        re = np.where((idx & 1) == 0, cfg.max_val, cfg.min_val).astype(np.int64)
        im = np.where((idx & 1) == 0, cfg.min_val, cfg.max_val).astype(np.int64)
    else:
        raise ValueError(f"Unknown extreme mode: {mode}")
    return re, im


def gen_directed_stage_overflow_dc_int(
    cfg: UltraFFTConfig,
    target_stage: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate constant DC integer input that FIRST overflows at target_stage under scale=[0]*M.

    For DC input with amplitude A under unscaled radix-4 FFT:
      After stage s (0-indexed), lane-0 amplitude is A * 4^(s+1).
    Picking A = floor(max_val / 4^target_stage) + 1 guarantees:
      - Stage < target_stage: A * 4^(s+1) <= max_val (no overflow)
      - Stage == target_stage: A * 4^(target_stage+1) > max_val (first overflow!)
    """
    denom = 4 ** (target_stage + 1)
    amp_int = max(1, (cfg.max_val // denom) + 1)
    amp_int = min(amp_int, cfg.max_val)
    re = np.full(cfg.fft_point, amp_int, dtype=np.int64)
    im = np.zeros(cfg.fft_point, dtype=np.int64)
    return re, im
