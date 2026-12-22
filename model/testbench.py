#!/usr/bin/env python3
"""
UltraFFT — OFDM Testbench & Verification
==========================================
Generates OFDM-like stimuli, runs through the UltraFFT model,
verifies against scipy FFT, and produces analysis plots.

Usage:
    source verification/.venv/bin/activate
    python model/testbench.py

Output:
    model/output/                — generated figures
    model/output/ofdm_freq.png   — frequency-domain comparison
    model/output/ofdm_error.png  — error analysis
    model/output/ofdm_constellation.png — constellation diagram
"""

import numpy as np
import matplotlib
matplotlib.use("Agg")  # non-interactive backend
import matplotlib.pyplot as plt
from scipy.fft import fft, ifft
from scipy.signal import get_window
import sys
import os

# Add model to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from model.ultra_fft import UltraFFTConfig, ultra_fft_1d, ultra_fft, float_to_fixed

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "output")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Default configuration matching RTL
CFG = UltraFFTConfig(
    fft_point=16384,
    data_width=16,
    frac_len=12,
    tw_width=16,
    round_mode="CONVERGENT",
)


# =========================================================================
# 1. OFDM Signal Generator
# =========================================================================
def generate_ofdm_signal(
    cfg: UltraFFTConfig,
    n_active: int = 1200,
    modulation: str = "QPSK",
    add_window: bool = True,
    seed: int = 42,
):
    """Generate an LTE-like OFDM symbol.

    Parameters
    ----------
    cfg : UltraFFTConfig
    n_active : int
        Number of active subcarriers (should be < FFT_POINT/2).
    modulation : str
        'QPSK' or '16QAM'.
    add_window : bool
        If True, apply a raised-cosine window in frequency domain.
    seed : int
        Random seed.

    Returns
    -------
    tx_sym : ndarray  (n_active,) complex
        Transmitted constellation symbols.
    sc_map : ndarray  (FFT_POINT,) complex
        Full subcarrier map (active + guard + DC).
    td_signal : ndarray  (FFT_POINT,) complex
        Time-domain signal (after IFFT).
    """
    rng = np.random.default_rng(seed)

    # Generate random constellation symbols
    if modulation == "QPSK":
        bits = rng.integers(0, 4, size=n_active)
        tx_sym = np.exp(1j * (bits * np.pi / 2 + np.pi / 4))  # Gray QPSK
    elif modulation == "16QAM":
        bits_i = rng.integers(0, 4, size=n_active)  # -3, -1, 1, 3
        bits_q = rng.integers(0, 4, size=n_active)
        tx_sym = (2 * bits_i - 3) + 1j * (2 * bits_q - 3)
        tx_sym = tx_sym / np.sqrt(10)  # normalize to unit average power
    else:
        raise ValueError(f"Unknown modulation: {modulation}")

    # Map to subcarriers: DC-centered, guard bands at edges
    sc_map = np.zeros(cfg.fft_point, dtype=complex)
    half = n_active // 2
    # Positive frequencies
    sc_map[1 : half + 1] = tx_sym[:half]
    # Negative frequencies
    sc_map[cfg.fft_point - half :] = tx_sym[half:]

    # Apply frequency-domain window (raised cosine on edges)
    if add_window and n_active > 20:
        ramp_len = min(40, n_active // 8)
        window = np.ones(n_active)
        window[:ramp_len] = 0.5 * (1 - np.cos(np.pi * np.arange(ramp_len) / ramp_len))
        window[-ramp_len:] = 0.5 * (1 - np.cos(np.pi * np.arange(ramp_len)[::-1] / ramp_len))
        sc_map[sc_map != 0] *= window

    # IFFT to time domain (with FFT shift for DC-centered)
    td_signal = ifft(np.fft.ifftshift(sc_map), n=cfg.fft_point) * np.sqrt(cfg.fft_point)

    return tx_sym, sc_map, td_signal


# =========================================================================
# 2. Compute via UltraFFT Model
# =========================================================================
def run_ultra_fft(td_signal: np.ndarray, cfg: UltraFFTConfig,
                   quantize: bool = False) -> np.ndarray:
    """Run time-domain signal through UltraFFT pipeline.

    Parameters
    ----------
    td_signal : ndarray (FFT_POINT,)
    cfg : UltraFFTConfig
    quantize : bool
        If True, apply input fixed-point quantization.

    Returns
    -------
    freq_out : ndarray (FFT_POINT,)
        FFT output in natural order.
    """
    if quantize:
        x = float_to_fixed(td_signal, cfg)
    else:
        x = td_signal.copy()

    return ultra_fft_1d(x, cfg, apply_rev=True)


# =========================================================================
# 3. Analysis & Plotting
# =========================================================================
def plot_results(td_signal, sc_map, ultra_out, ref_out, cfg, modulation, fname_prefix):
    """Generate verification plots."""

    plt.rcParams.update({
        "figure.dpi": 150,
        "font.size": 9,
        "axes.titlesize": 11,
        "axes.labelsize": 10,
    })

    # --- Figure 1: Frequency Domain Comparison ---
    fig, axes = plt.subplots(2, 2, figsize=(14, 10))

    # Normalize
    ref_mag = np.abs(ref_out)
    ultra_mag = np.abs(ultra_out)

    # Top-left: full spectrum
    ax = axes[0, 0]
    freq_axis = np.arange(-cfg.fft_point // 2, cfg.fft_point // 2)
    ax.plot(freq_axis, np.fft.fftshift(20 * np.log10(ref_mag + 1e-15)),
            "b-", alpha=0.7, linewidth=0.5, label="scipy FFT")
    ax.plot(freq_axis, np.fft.fftshift(20 * np.log10(ultra_mag + 1e-15)),
            "r--", alpha=0.7, linewidth=0.5, label="UltraFFT")
    ax.set_xlabel("Subcarrier Index")
    ax.set_ylabel("Magnitude [dB]")
    ax.set_title(f"Frequency Spectrum ({modulation}, N={cfg.fft_point})")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Top-right: zoom to active band
    ax = axes[0, 1]
    zoom = 2000
    ax.plot(freq_axis[cfg.fft_point//2 - zoom : cfg.fft_point//2 + zoom],
            20 * np.log10(np.fft.fftshift(ref_mag)[cfg.fft_point//2 - zoom : cfg.fft_point//2 + zoom] + 1e-15),
            "b-", alpha=0.8, linewidth=0.6, label="scipy FFT")
    ax.plot(freq_axis[cfg.fft_point//2 - zoom : cfg.fft_point//2 + zoom],
            20 * np.log10(np.fft.fftshift(ultra_mag)[cfg.fft_point//2 - zoom : cfg.fft_point//2 + zoom] + 1e-15),
            "r--", alpha=0.8, linewidth=0.6, label="UltraFFT")
    ax.set_xlabel("Subcarrier Index")
    ax.set_ylabel("Magnitude [dB]")
    ax.set_title(f"Active Subcarrier Band (±{zoom})")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Bottom-left: error per bin
    ax = axes[1, 0]
    error = np.abs(ultra_out - ref_out)
    ax.semilogy(np.arange(cfg.fft_point), error, "k-", linewidth=0.3)
    ax.axhline(np.max(error), color="r", linestyle=":", label=f"max={np.max(error):.2e}")
    ax.set_xlabel("Bin Index")
    ax.set_ylabel("Absolute Error")
    ax.set_title("Per-Bin Error (UltraFFT vs scipy FFT)")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Bottom-right: constellation of recovered symbols
    ax = axes[1, 1]
    # Extract active subcarriers from UltraFFT output
    n_active = np.sum(sc_map != 0)
    half = n_active // 2
    recovered = np.zeros(n_active, dtype=complex)
    recovered[:half] = np.fft.fftshift(ultra_out)[1 : half + 1]
    recovered[half:] = np.fft.fftshift(ultra_out)[cfg.fft_point - half :]
    ax.plot(np.real(recovered), np.imag(recovered), "b.", markersize=1, alpha=0.5)
    ax.set_xlabel("In-Phase")
    ax.set_ylabel("Quadrature")
    ax.set_title(f"Recovered Constellation ({modulation})")
    ax.axis("equal")
    ax.grid(True, alpha=0.3)

    plt.tight_layout()
    fig.savefig(os.path.join(OUTPUT_DIR, f"{fname_prefix}_freq.png"),
                bbox_inches="tight")
    plt.close(fig)

    # --- Figure 2: Time Domain & Error Distribution ---
    fig, axes = plt.subplots(1, 3, figsize=(16, 5))

    # Time domain (first 256 samples)
    ax = axes[0]
    n_show = min(256, cfg.fft_point)
    t = np.arange(n_show)
    ax.plot(t, np.real(td_signal[:n_show]), "b-", linewidth=0.7, label="Real")
    ax.plot(t, np.imag(td_signal[:n_show]), "r-", linewidth=0.7, label="Imag")
    ax.set_xlabel("Sample")
    ax.set_ylabel("Amplitude")
    ax.set_title(f"Time-Domain Signal (first {n_show} samples)")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Error histogram
    ax = axes[1]
    error_mag = np.abs(ultra_out - ref_out)
    ax.hist(np.log10(error_mag + 1e-18), bins=80, color="steelblue", edgecolor="none")
    ax.set_xlabel("log10(Error)")
    ax.set_ylabel("Count")
    ax.set_title("Error Distribution (log scale)")
    ax.grid(True, alpha=0.3)

    # Phase error on active subcarriers
    ax = axes[2]
    recovered_flat = recovered[recovered != 0] if np.any(recovered != 0) else recovered
    tx_sym_flat = np.zeros_like(recovered_flat)  # placeholder
    if len(recovered_flat) > 0:
        ax.scatter(np.real(recovered_flat), np.imag(recovered_flat),
                   s=2, alpha=0.5, c="steelblue")
    ax.set_xlabel("In-Phase")
    ax.set_ylabel("Quadrature")
    ax.set_title("Recovered Symbols (IQ Plane)")
    ax.axis("equal")
    ax.grid(True, alpha=0.3)

    plt.tight_layout()
    fig.savefig(os.path.join(OUTPUT_DIR, f"{fname_prefix}_detail.png"),
                bbox_inches="tight")
    plt.close(fig)


# =========================================================================
# 4. Main
# =========================================================================
def main():
    print("=" * 60)
    print(" UltraFFT OFDM Testbench")
    print(f" FFT_POINT={CFG.fft_point}  DATA_WIDTH={CFG.data_width}")
    print(f" FRAC_LEN={CFG.frac_len}  ROUND={CFG.round_mode}")
    print("=" * 60)

    test_cases = [
        {"modulation": "QPSK", "n_active": 1200, "seed": 42},
        {"modulation": "16QAM", "n_active": 1200, "seed": 123},
        {"modulation": "QPSK", "n_active": 3000, "seed": 456},
        {"modulation": "QPSK", "n_active": 600, "seed": 789, "quantize": True},
    ]

    for i, tc in enumerate(test_cases):
        mod = tc["modulation"]
        n_act = tc["n_active"]
        seed = tc["seed"]
        quant = tc.get("quantize", False)

        print(f"\n[{i+1}/{len(test_cases)}] {mod}, {n_act} active SCs"
              f"{' (quantized input)' if quant else ''}")

        # Generate OFDM signal
        tx_sym, sc_map, td_signal = generate_ofdm_signal(
            CFG, n_active=n_act, modulation=mod, seed=seed
        )

        # Run through UltraFFT model
        ultra_out = run_ultra_fft(td_signal, CFG, quantize=quant)

        # Reference: scipy FFT
        ref_out = fft(td_signal if not quant else float_to_fixed(td_signal, CFG),
                      n=CFG.fft_point)

        # Metrics
        max_err = np.max(np.abs(ultra_out - ref_out))
        rel_err = max_err / np.max(np.abs(ref_out))
        rms_err = np.sqrt(np.mean(np.abs(ultra_out - ref_out) ** 2))

        print(f"  Max error:  {max_err:.3e}")
        print(f"  Rel error:  {rel_err:.3e}")
        print(f"  RMS error:  {rms_err:.3e}")
        print(f"  Match:      {np.allclose(ultra_out, ref_out, rtol=1e-10)}")

        # Plot
        prefix = f"ofdm_{mod}_{n_act}sc"
        if quant:
            prefix += "_q"
        plot_results(td_signal, sc_map, ultra_out, ref_out, CFG, mod, prefix)

    print(f"\nAll figures saved to: {OUTPUT_DIR}/")
    print("Done.")


if __name__ == "__main__":
    main()
