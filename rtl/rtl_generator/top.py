#!/usr/bin/env python3
"""
UltraFFT RTL Generator — Parameterized IP Generator Entry Point
================================================================
Generates all SystemVerilog RTL files for a configurable 4-way parallel
radix-4 pipelined FFT IP core.

Usage:
    python rtl/rtl_generator/top.py
    python rtl/rtl_generator/top.py --fft-point 4096 --data-width 16 --tw-width 16
    python rtl/rtl_generator/top.py --fft-point 16384 --round-mode CONVERGENT --no-bit-rev
    python rtl/rtl_generator/top.py --dry-run
"""

import argparse
import math
import os
import sys

_this_dir = os.path.dirname(os.path.abspath(__file__))
if _this_dir not in sys.path:
    sys.path.insert(0, _this_dir)

from gen_ultra_fft_tw_rom import generate_twiddle_rom_module
from gen_ultra_fft_butterfly import generate_flat_butterfly_r4
from gen_ultra_fft_commutator import gen_fft_commutator
from gen_ultra_fft_stage import gen_fft_stage
from gen_ultra_fft_bit_rev import generate_bit_rev_module
from gen_ultra_fft_top import generate_top_module


DEFAULT_CONFIG = {
    "FFT_POINT":      16384,
    "DATA_WIDTH":     16,
    "TW_WIDTH":       16,
    "ROUND_MODE":     "CONVERGENT",
    "ENABLE_BIT_REV": True,
}

DEFAULT_RTL_DIR = os.path.dirname(_this_dir)


def validate_config(cfg: dict) -> None:
    n = cfg["FFT_POINT"]
    if n < 16 or (n & (n - 1)) != 0 or int(math.log2(n)) % 2 != 0:
        raise ValueError(f"FFT_POINT must be a power of 4 >= 16 (e.g. 64, 256, 1024, 4096, 16384), got {n}")
    if cfg["DATA_WIDTH"] < 4 or cfg["DATA_WIDTH"] > 32:
        raise ValueError(f"DATA_WIDTH must be in [4, 32], got {cfg['DATA_WIDTH']}")
    if cfg["TW_WIDTH"] < 4 or cfg["TW_WIDTH"] > 32:
        raise ValueError(f"TW_WIDTH must be in [4, 32], got {cfg['TW_WIDTH']}")
    if cfg["ROUND_MODE"] not in ("CONVERGENT", "HALF_UP", "TRUNCATE"):
        raise ValueError(f"Unsupported ROUND_MODE: {cfg['ROUND_MODE']}")


def build_generators(cfg: dict) -> dict:
    return {
        "ultra_fft_tw_rom.sv": (
            generate_twiddle_rom_module,
            {"fft_point": cfg["FFT_POINT"], "tw_width": cfg["TW_WIDTH"]},
        ),
        "ultra_fft_btf.sv": (
            generate_flat_butterfly_r4,
            {
                "data_width": cfg["DATA_WIDTH"],
                "tw_width": cfg["TW_WIDTH"],
                "round_mode": cfg["ROUND_MODE"],
            },
        ),
        "ultra_fft_commutator.sv": (
            gen_fft_commutator,
            {"fft_point": cfg["FFT_POINT"], "data_width": cfg["DATA_WIDTH"]},
        ),
        "ultra_fft_stage.sv": (
            gen_fft_stage,
            {
                "fft_point": cfg["FFT_POINT"],
                "data_width": cfg["DATA_WIDTH"],
                "tw_width": cfg["TW_WIDTH"],
            },
        ),
        "ultra_fft_bit_rev.sv": (
            generate_bit_rev_module,
            {"fft_point": cfg["FFT_POINT"], "data_width": cfg["DATA_WIDTH"]},
        ),
        "ultra_fft_top.sv": (
            generate_top_module,
            {
                "fft_point": cfg["FFT_POINT"],
                "data_width": cfg["DATA_WIDTH"],
                "tw_width": cfg["TW_WIDTH"],
                "enable_bit_rev": cfg["ENABLE_BIT_REV"],
            },
        ),
    }


def generate_all(cfg: dict, out_dir: str, dry_run: bool = False) -> list:
    validate_config(cfg)
    generators = build_generators(cfg)

    if not dry_run:
        os.makedirs(out_dir, exist_ok=True)

    generated_files = []
    for filename, (gen_func, kwargs) in generators.items():
        output_path = os.path.join(out_dir, filename)
        print(f"[GEN] {filename:<28s} ... ", end="", flush=True)
        sv_code = gen_func(**kwargs)

        if dry_run:
            print(f"OK ({len(sv_code)} chars, {sv_code.count(chr(10))} lines)")
        else:
            with open(output_path, "w") as f:
                f.write(sv_code)
            size_kb = os.path.getsize(output_path) / 1024
            print(f"-> {output_path} ({sv_code.count(chr(10))} lines, {size_kb:.1f} KB)")
            generated_files.append(filename)

    return generated_files


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="UltraFFT Parameterized RTL Generator")
    parser.add_argument("--fft-point", type=int, default=DEFAULT_CONFIG["FFT_POINT"],
                        help="FFT size (power of 4 >= 16, default: 16384)")
    parser.add_argument("--data-width", type=int, default=DEFAULT_CONFIG["DATA_WIDTH"],
                        help="Input/output sample bit width per real/imag (default: 16)")
    parser.add_argument("--tw-width", type=int, default=DEFAULT_CONFIG["TW_WIDTH"],
                        help="Twiddle factor bit width in Q2.(TW_WIDTH-2) (default: 16)")
    parser.add_argument("--round-mode", type=str, default=DEFAULT_CONFIG["ROUND_MODE"],
                        choices=["CONVERGENT", "HALF_UP", "TRUNCATE"],
                        help="Butterfly rounding mode (default: CONVERGENT)")
    parser.add_argument("--no-bit-rev", action="store_true",
                        help="Disable output digit-reversal stage by default")
    parser.add_argument("--out-dir", type=str, default=DEFAULT_RTL_DIR,
                        help=f"Output directory for generated .sv files (default: {DEFAULT_RTL_DIR})")
    parser.add_argument("--dry-run", action="store_true",
                        help="Validate generation without writing files")
    return parser.parse_args()


def main():
    args = parse_args()
    cfg = {
        "FFT_POINT":      args.fft_point,
        "DATA_WIDTH":     args.data_width,
        "TW_WIDTH":       args.tw_width,
        "ROUND_MODE":     args.round_mode,
        "ENABLE_BIT_REV": not args.no_bit_rev,
    }

    print("=" * 64)
    print(" UltraFFT Parameterized RTL Generator")
    print(f" FFT_POINT={cfg['FFT_POINT']} (stages={int(math.log2(cfg['FFT_POINT']))//2})  "
          f"DATA_WIDTH={cfg['DATA_WIDTH']}  TW_WIDTH={cfg['TW_WIDTH']} (Q2.{cfg['TW_WIDTH']-2})")
    print(f" ROUND_MODE={cfg['ROUND_MODE']}  ENABLE_BIT_REV={cfg['ENABLE_BIT_REV']}")
    print(f" Output dir: {args.out_dir}")
    print("=" * 64)

    try:
        generate_all(cfg, out_dir=args.out_dir, dry_run=args.dry_run)
    except Exception as e:
        print(f"\n[ERROR] {e}")
        sys.exit(1)

    if not args.dry_run:
        print("\nDone.")


if __name__ == "__main__":
    main()
