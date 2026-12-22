#!/usr/bin/env python3
"""
UltraFFT Automated Cocotb + Verilator Regression Runner
========================================================
Drives repeatable regressions defined in regression_list.json:
  - Generates config-specific RTL into isolated build directories (cached by config)
  - Runs Verilator + Cocotb per test case (or negative CLI / lint checks)
  - Collects pass/fail, timing, and error summaries into timestamped log folders

Usage:
    python3 verification/regression/run_regression.py --list
    python3 verification/regression/run_regression.py --suite smoke
    python3 verification/regression/run_regression.py --suite full --python /path/to/cocotb/python
    python3 verification/regression/run_regression.py --id F-SIG-02 A-OVF-01
    python3 verification/regression/run_regression.py --suite param_matrix --dry-run
"""

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

REG_DIR = os.path.dirname(os.path.abspath(__file__))
VERIF_DIR = os.path.dirname(REG_DIR)
ROOT_DIR = os.path.dirname(VERIF_DIR)
GEN_SCRIPT = os.path.join(ROOT_DIR, "rtl", "rtl_generator", "top.py")
REG_LIST_PATH = os.path.join(REG_DIR, "regression_list.json")
BUILD_ROOT = os.path.join(VERIF_DIR, "sim_build", "regression")
LOG_ROOT = os.path.join(VERIF_DIR, "logs")

ALL_RTL_FILES = [
    "ultra_fft_tw_rom.sv",
    "ultra_fft_btf.sv",
    "ultra_fft_commutator.sv",
    "ultra_fft_stage.sv",
    "ultra_fft_bit_rev.sv",
    "ultra_fft_top.sv",
]


def load_regression_list() -> dict:
    with open(REG_LIST_PATH, "r") as f:
        return json.load(f)


def resolve_python(explicit_py: str | None) -> str:
    if explicit_py:
        return explicit_py
    venv_py = os.path.join(VERIF_DIR, ".venv", "bin", "python")
    if os.path.isfile(venv_py) and os.access(venv_py, os.X_OK):
        return venv_py
    return sys.executable


def find_cocotb_makefile_dir(py_exe: str) -> str | None:
    cmd = [
        py_exe, "-c",
        "import os, site, glob; "
        "paths = [p for b in site.getsitepackages() for p in glob.glob(os.path.join(b, '**/Makefile.sim'), recursive=True)]; "
        "print(os.path.dirname(paths[0]) if paths else '')"
    ]
    try:
        out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL).strip()
        return out or None
    except Exception:
        return None


def cfg_key(rc: dict) -> str:
    rev = 1 if rc.get("enable_bit_rev", True) else 0
    return f"N{rc['fft_point']}_D{rc['data_width']}_T{rc['tw_width']}_{rc['round_mode']}_rev{rev}"


def ensure_rtl(rc: dict) -> str:
    """Generate RTL for rc into an isolated cached directory."""
    out_dir = os.path.join(BUILD_ROOT, "rtl", cfg_key(rc))
    marker = os.path.join(out_dir, ".generated.json")
    if os.path.isfile(marker):
        return out_dir

    os.makedirs(out_dir, exist_ok=True)
    cmd = [
        sys.executable, GEN_SCRIPT,
        "--fft-point", str(rc["fft_point"]),
        "--data-width", str(rc["data_width"]),
        "--tw-width", str(rc["tw_width"]),
        "--round-mode", str(rc["round_mode"]),
        "--out-dir", out_dir,
    ]
    if not rc.get("enable_bit_rev", True):
        cmd.append("--no-bit-rev")

    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    with open(marker, "w") as f:
        json.dump(rc, f, indent=2)
    return out_dir


def run_cli_negative_test(log_path: str) -> tuple[bool, str]:
    bad_cases = [
        ["--fft-point", "32"],
        ["--fft-point", "8"],
        ["--fft-point", "100"],
        ["--data-width", "2"],
        ["--data-width", "40"],
        ["--tw-width", "3"],
        ["--round-mode", "INVALID"],
    ]
    lines = []
    ok = True
    for args in bad_cases:
        p = subprocess.run(
            [sys.executable, GEN_SCRIPT, "--dry-run"] + args,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        lines.append(f"ARGS={args} -> rc={p.returncode}\n{p.stdout.strip()}\n")
        if p.returncode == 0:
            ok = False
    with open(log_path, "w") as f:
        f.write("\n".join(lines))
    return ok, "All invalid CLI args rejected" if ok else "An invalid CLI arg unexpectedly succeeded"


def run_lint_matrix_test(all_tests: list[dict], log_path: str) -> tuple[bool, str]:
    seen = {}
    for t in all_tests:
        if t.get("kind") == "cocotb" and "P-MAT-" in t["id"]:
            seen[cfg_key(t["rtl_config"])] = t["rtl_config"]

    lines = []
    ok = True
    for k, rc in seen.items():
        rtl_dir = ensure_rtl(rc)
        svs = [os.path.join(rtl_dir, fn) for fn in ALL_RTL_FILES]
        cmd = ["verilator", "--lint-only", "-Wall", "--top-module", "ultra_fft_top"] + svs
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        lines.append(f"=== LINT {k} (rc={p.returncode}) ===\n{p.stdout}\n")
        if p.returncode != 0:
            ok = False
    with open(log_path, "w") as f:
        f.write("\n".join(lines))
    return ok, f"Linted {len(seen)} IP configs cleanly" if ok else "Lint warnings/errors found"


def parse_results_xml(xml_path: str) -> tuple[bool, str]:
    if not os.path.isfile(xml_path):
        return False, "results.xml not generated"
    tree = ET.parse(xml_path)
    root = tree.getroot()
    tcs = list(root.iter("testcase"))
    if not tcs:
        return False, "No testcase recorded in results.xml"
    for tc in tcs:
        fail = tc.find("failure")
        if fail is not None:
            return False, fail.attrib.get("error_msg", fail.text or "Assertion failure")
    return True, f"{len(tcs)} cocotb testcase(s) passed"


def _questa_env(base_env: dict) -> dict:
    env = base_env.copy()
    questa_bin = "/home/devin/altera/25.1std/questa_fse/linux_x86_64"
    lic_file = "/home/devin/altera/LR-221709_License.dat"
    if os.path.isdir(questa_bin) and questa_bin not in env.get("PATH", ""):
        env["PATH"] = questa_bin + os.pathsep + env.get("PATH", "")
    if os.path.isfile(lic_file):
        env.setdefault("SALT_LICENSE_SERVER", lic_file)
        env.setdefault("LM_LICENSE_FILE", lic_file)
    return env


def run_cocotb_test(
    test: dict,
    py_exe: str,
    cocotb_mk_dir: str,
    log_path: str,
    sim: str = "verilator",
    trace: bool = False,
) -> tuple[bool, str]:
    rc = test["rtl_config"]
    rtl_dir = ensure_rtl(rc)
    toplevel = test["toplevel"]

    rtl_files = test.get("rtl_files", ALL_RTL_FILES)
    sources = [os.path.join(rtl_dir, fn) for fn in rtl_files]
    if toplevel == "tb_harness":
        sources.append(os.path.join(VERIF_DIR, "tb_harness.sv"))

    build_tag = f"{sim}_{cfg_key(rc)}_{toplevel}"
    if "stage" in rc:
        build_tag += f"_st{rc['stage']}"
    sim_build = os.path.join(BUILD_ROOT, "sim", build_tag)
    os.makedirs(sim_build, exist_ok=True)
    results_xml = os.path.join(sim_build, f"results_{test['id']}.xml")
    if os.path.exists(results_xml):
        os.remove(results_xml)

    env = _questa_env(os.environ) if sim == "questa" else os.environ.copy()

    if sim == "questa":
        compile_args = ["-sv"]
        sim_args = []
        if toplevel == "tb_harness":
            sim_args += [
                f"-gFFT_POINT={rc['fft_point']}",
                f"-gDATA_WIDTH={rc['data_width']}",
                f"-gTW_WIDTH={rc['tw_width']}",
                f"-gENABLE_BIT_REV={1 if rc.get('enable_bit_rev', True) else 0}",
            ]
        elif toplevel == "ultra_fft_commutator" and "stage" in rc:
            sim_args.append(f"-gSTAGE={rc['stage']}")
        if trace:
            wlf_path = os.path.join(sim_build, f"{test['id']}.wlf")
            sim_args += ["-voptargs=+acc", "-wlf", wlf_path, "-do", f"log -r /{toplevel}/*"]
        extra_args = []
        plusargs = []
    else:
        compile_args = ["-Wno-WIDTHEXPAND", "-Wno-TIMESCALEMOD", "-Wno-DECLFILENAME"]
        if toplevel == "tb_harness":
            compile_args += [
                f"-GFFT_POINT={rc['fft_point']}",
                f"-GDATA_WIDTH={rc['data_width']}",
                f"-GTW_WIDTH={rc['tw_width']}",
                f"-GENABLE_BIT_REV={1 if rc.get('enable_bit_rev', True) else 0}",
            ]
        elif toplevel == "ultra_fft_commutator" and "stage" in rc:
            compile_args.append(f"-GSTAGE={rc['stage']}")
        sim_args = []
        extra_args = ["--trace-fst", "--trace-structs"] if trace else []
        plusargs = ["+TRACE"] if trace else []

    env.update({
        "SIM": sim,
        "TOPLEVEL_LANG": "verilog",
        "VERILOG_SOURCES": " ".join(sources),
        "TOPLEVEL": toplevel,
        "MODULE": test["cocotb_module"],
        "COCOTB_TEST_MODULES": test["cocotb_module"],
        "TESTCASE": test["cocotb_testcase"],
        "COCOTB_TEST_FILTER": test["cocotb_testcase"],
        "SIM_BUILD": sim_build,
        "COCOTB_RESULTS_FILE": results_xml,
        "COMPILE_ARGS": " ".join(compile_args),
        "SIM_ARGS": " ".join(sim_args),
        "EXTRA_ARGS": " ".join(extra_args),
        "PLUSARGS": " ".join(plusargs),
        "PYTHONPATH": VERIF_DIR + os.pathsep + env.get("PYTHONPATH", ""),
        "PATH": os.path.dirname(py_exe) + os.pathsep + env.get("PATH", ""),
        "ULTRAFFT_FFT_POINT": str(rc["fft_point"]),
        "ULTRAFFT_DATA_WIDTH": str(rc["data_width"]),
        "ULTRAFFT_FRAC_LEN": str(max(1, rc["data_width"] - 4)),
        "ULTRAFFT_TW_WIDTH": str(rc["tw_width"]),
        "ULTRAFFT_ROUND_MODE": str(rc["round_mode"]),
        "ULTRAFFT_ENABLE_BIT_REV": "1" if rc.get("enable_bit_rev", True) else "0",
    })
    if "stage" in rc:
        env["ULTRAFFT_STAGE"] = str(rc["stage"])

    mk_file = os.path.join(cocotb_mk_dir, "Makefile.sim")
    cmd = ["make", "-f", mk_file, f"RESULTS_FILE={results_xml}"]
    p = subprocess.run(cmd, cwd=VERIF_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    with open(log_path, "w") as f:
        f.write(p.stdout)

    if p.returncode != 0:
        return False, f"Simulator exit code {p.returncode} (see {os.path.basename(log_path)})"
    return parse_results_xml(results_xml)


def print_list(reg_data: dict):
    print("Available Regression Suites:")
    for name, desc in reg_data["suites"].items():
        cnt = sum(1 for t in reg_data["tests"] if name in t["suites"])
        print(f"  {name:<14s} ({cnt:2d} tests) — {desc}")
    print("\nTest Cases:")
    print(f"  {'ID':<10s} {'PRI':<4s} {'KIND':<12s} {'CONFIG':<26s} {'SUITES':<28s} DESCRIPTION")
    print("  " + "-" * 115)
    for t in reg_data["tests"]:
        rc = t.get("rtl_config")
        cstr = cfg_key(rc) if rc else "-"
        suites = ",".join(t["suites"])
        print(f"  {t['id']:<10s} {t['priority']:<4s} {t['kind']:<12s} {cstr:<26s} {suites:<28s} {t['description']}")


def main():
    parser = argparse.ArgumentParser(description="UltraFFT Repeatable Regression Runner")
    parser.add_argument("--list", action="store_true", help="List all suites and test cases")
    parser.add_argument("--suite", type=str, default="smoke", help="Suite name to run (default: smoke)")
    parser.add_argument("--id", nargs="+", help="Run specific test ID(s), overrides --suite")
    parser.add_argument("--tc", nargs="+", help="Run testcase(s) by ID or cocotb testcase name")
    parser.add_argument("--sim", choices=["verilator", "questa"], default="verilator",
                        help="Simulator backend (default: verilator)")
    parser.add_argument("--python", type=str, default=None, help="Python executable with cocotb installed")
    parser.add_argument("--trace", action="store_true", help="Enable waveform dumping (FST / WLF)")
    parser.add_argument("--dry-run", action="store_true", help="Print selected tests without executing")
    parser.add_argument("--clean", action="store_true", help="Clean cached regression build dir before run")
    args = parser.parse_args()

    reg_data = load_regression_list()
    if args.list:
        print_list(reg_data)
        return

    all_tests = reg_data["tests"]
    if args.tc:
        tc_set = set(args.tc)
        selected = [
            t for t in all_tests
            if t["id"] in tc_set or t.get("cocotb_testcase") in tc_set
        ]
        matched_keys = {t["id"] for t in selected} | {t.get("cocotb_testcase") for t in selected}
        missing = tc_set - matched_keys
        if missing:
            print(f"[ERROR] Unknown testcase(s): {sorted(missing)}. Use --list to inspect available testcases.")
            sys.exit(2)
        run_label = "tc_" + "_".join(sorted(tc_set))
    elif args.id:
        id_set = set(args.id)
        selected = [t for t in all_tests if t["id"] in id_set]
        missing = id_set - {t["id"] for t in selected}
        if missing:
            print(f"[ERROR] Unknown test ID(s): {sorted(missing)}")
            sys.exit(2)
        run_label = "custom_" + "_".join(sorted(id_set))
    else:
        if args.suite not in reg_data["suites"]:
            print(f"[ERROR] Unknown suite '{args.suite}'. Use --list to inspect suites.")
            sys.exit(2)
        selected = [t for t in all_tests if args.suite in t["suites"]]
        run_label = args.suite

    if args.dry_run:
        print(f"[DRY-RUN] Suite '{run_label}' ({len(selected)} tests):")
        for t in selected:
            rc = t.get("rtl_config")
            cstr = cfg_key(rc) if rc else "-"
            print(f"  - {t['id']:<10s} [{t['priority']}] ({t['kind']}) {cstr:<26s} -> {t.get('cocotb_testcase', t['kind'])}")
        return

    if args.clean and os.path.isdir(BUILD_ROOT):
        shutil.rmtree(BUILD_ROOT)

    need_cocotb = any(t["kind"] == "cocotb" for t in selected)
    py_exe = resolve_python(args.python)
    cocotb_mk_dir = find_cocotb_makefile_dir(py_exe) if need_cocotb else None
    if need_cocotb and not cocotb_mk_dir:
        print(f"[ERROR] cocotb not found in Python interpreter: {py_exe}")
        print("        Rebuild verification/.venv for your current Python with:")
        print("          rm -rf verification/.venv && python3 -m venv verification/.venv && \\")
        print("          verification/.venv/bin/pip install cocotb numpy")
        sys.exit(2)

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    run_log_dir = os.path.join(LOG_ROOT, f"regression_{run_label}_{ts}")
    os.makedirs(run_log_dir, exist_ok=True)

    print("=" * 80)
    print(f" UltraFFT Regression Run: suite={run_label}  tests={len(selected)}")
    print(f" Python: {py_exe}  |  Logs: {run_log_dir}")
    print("=" * 80)

    records = []
    n_pass = 0
    for idx, t in enumerate(selected, 1):
        t0 = time.monotonic()
        log_path = os.path.join(run_log_dir, f"{t['id']}.log")
        if t["kind"] == "cli_negative":
            ok, msg = run_cli_negative_test(log_path)
        elif t["kind"] == "lint":
            ok, msg = run_lint_matrix_test(all_tests, log_path)
        else:
            ok, msg = run_cocotb_test(t, py_exe, cocotb_mk_dir, log_path, sim=args.sim, trace=args.trace)
        dt = time.monotonic() - t0
        status = "PASS" if ok else "FAIL"
        if ok:
            n_pass += 1
        print(f"  [{idx:2d}/{len(selected):2d}] {t['id']:<10s} {status:<4s} ({dt:6.2f}s)  {msg}")
        records.append({
            "id": t["id"],
            "priority": t["priority"],
            "status": status,
            "duration_s": round(dt, 3),
            "message": msg,
            "log": log_path,
        })

    # Write JSON & Markdown summary reports
    summary_json = os.path.join(run_log_dir, "summary.json")
    with open(summary_json, "w") as f:
        json.dump({
            "suite": run_label,
            "timestamp": ts,
            "total": len(selected),
            "passed": n_pass,
            "failed": len(selected) - n_pass,
            "results": records,
        }, f, indent=2)

    summary_md = os.path.join(run_log_dir, "summary.md")
    md_lines = [
        f"# UltraFFT Regression Report — `{run_label}` ({ts})\n",
        f"- **Total**: {len(selected)} | **Passed**: {n_pass} | **Failed**: {len(selected) - n_pass}\n",
        "| ID | Priority | Status | Duration (s) | Details |",
        "| :--- | :---: | :---: | :---: | :--- |",
    ]
    for r in records:
        md_lines.append(f"| `{r['id']}` | {r['priority']} | **{r['status']}** | {r['duration_s']:.2f} | {r['message']} |")
    with open(summary_md, "w") as f:
        f.write("\n".join(md_lines) + "\n")

    print("=" * 80)
    print(f" Summary: {n_pass}/{len(selected)} PASSED  |  Report: {summary_md}")
    print("=" * 80)

    if n_pass != len(selected):
        sys.exit(1)


if __name__ == "__main__":
    main()
