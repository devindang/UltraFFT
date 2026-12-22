"""
UltraFFT Cocotb Bus Functional Model (Driver + Monitor)
=======================================================
Provides cycle-accurate driving and monitoring for ultra_fft_top / tb_harness.
"""

from dataclasses import dataclass
from typing import Optional, Sequence

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge
import numpy as np

from env.fft_ref import FFTReferenceModel


@dataclass
class CapturedFrame:
    re_int: np.ndarray          # (N,) int64
    im_int: np.ndarray          # (N,) int64
    start_cycle: int            # global cycle index of dout_start
    end_cycle: int              # global cycle index of last valid cycle
    continuous: bool            # True if dout_vld stayed 1 for all N/4 cycles without gap
    ovflo_stg_mask: int         # OR-accumulated sts_ovflo_stg across simulation window
    any_ovflo: bool


class UltraFFTBFM:
    """Driver & Monitor wrapper for tb_harness / ultra_fft_top."""

    def __init__(self, dut, rm: FFTReferenceModel, clk_period_ns: int = 10):
        self.dut = dut
        self.rm = rm
        self.cfg = rm.cfg
        self.clk_period_ns = clk_period_ns
        self.cycle = 0
        self._clk_started = False
        self._ovflo_stg_acc = 0
        self._any_ovflo_acc = False

    def start_clock(self):
        if not self._clk_started:
            cocotb.start_soon(Clock(self.dut.clk, self.clk_period_ns, unit="ns").start())
            cocotb.start_soon(self._cycle_counter())
            self._clk_started = True

    async def _cycle_counter(self):
        while True:
            await RisingEdge(self.dut.clk)
            self.cycle += 1
            if int(self.dut.rst.value) == 0:
                self._ovflo_stg_acc |= int(self.dut.sts_ovflo_stg.value)
                if int(self.dut.sts_ovflo.value) == 1:
                    self._any_ovflo_acc = True

    def clear_ovflo_sticky(self):
        self._ovflo_stg_acc = 0
        self._any_ovflo_acc = False

    @property
    def ovflo_stg_sticky(self) -> int:
        return self._ovflo_stg_acc

    @property
    def any_ovflo_sticky(self) -> bool:
        return self._any_ovflo_acc

    async def reset(self, scale_sch: Optional[Sequence[int]] = None, cycles: int = 5):
        self.start_clock()
        if scale_sch is None:
            scale_sch = [1] * self.cfg.num_stages
        self.dut.rst.value = 1
        self.dut.din.value = 0
        self.dut.din_vld.value = 0
        self.dut.din_start.value = 0
        self.dut.cfg_scale.value = self.rm.pack_scale_sch(scale_sch)
        await ClockCycles(self.dut.clk, cycles)
        self.dut.rst.value = 0
        self.clear_ovflo_sticky()
        await ClockCycles(self.dut.clk, 2)

    def set_scale(self, scale_sch: Sequence[int]):
        self.dut.cfg_scale.value = self.rm.pack_scale_sch(scale_sch)

    async def drive_frame_int(
        self,
        re_1d: np.ndarray,
        im_1d: np.ndarray,
        assert_start: bool = True,
        deassert_after: bool = True,
        bubble_cycles: Optional[set[int]] = None,
    ) -> int:
        """Drive one N-point frame (N/4 cycles). Returns cycle when first beat is sampled."""
        re_4 = np.asarray(re_1d, dtype=np.int64).reshape((4, self.cfg.bank_depth), order="F")
        im_4 = np.asarray(im_1d, dtype=np.int64).reshape((4, self.cfg.bank_depth), order="F")

        first_sample_cycle = -1
        for cyc in range(self.cfg.bank_depth):
            if bubble_cycles and cyc in bubble_cycles:
                await RisingEdge(self.dut.clk)
                self.dut.din_vld.value = 0
                self.dut.din_start.value = 0
                self.dut.din.value = 0

            await RisingEdge(self.dut.clk)
            self.dut.din.value = self.rm.pack_lanes_int(re_4[:, cyc], im_4[:, cyc])
            self.dut.din_vld.value = 1
            self.dut.din_start.value = 1 if (cyc == 0 and assert_start) else 0
            if cyc == 0:
                first_sample_cycle = self.cycle + 1

        if deassert_after:
            await RisingEdge(self.dut.clk)
            self.dut.din_vld.value = 0
            self.dut.din_start.value = 0
            self.dut.din.value = 0

        return first_sample_cycle

    async def capture_frames(
        self,
        num_frames: int,
        timeout_cycles: Optional[int] = None,
    ) -> list[CapturedFrame]:
        """Monitor dout_vld/dout_start and capture num_frames complete N-point frames."""
        if timeout_cycles is None:
            timeout_cycles = (num_frames + 4) * self.cfg.bank_depth + 2000

        frames: list[CapturedFrame] = []
        waited = 0
        for f_idx in range(num_frames):
            re_4 = np.zeros((4, self.cfg.bank_depth), dtype=np.int64)
            im_4 = np.zeros((4, self.cfg.bank_depth), dtype=np.int64)
            cap = 0
            start_cyc = -1
            end_cyc = -1
            continuous = True
            prev_vld = False

            while cap < self.cfg.bank_depth:
                await RisingEdge(self.dut.clk)
                waited += 1
                if waited > timeout_cycles:
                    raise TimeoutError(
                        f"Capture timeout on frame {f_idx}/{num_frames}: "
                        f"got {cap}/{self.cfg.bank_depth} cycles after {waited} waits"
                    )
                vld = int(self.dut.dout_vld.value)
                if vld == 1:
                    if cap == 0:
                        assert int(self.dut.dout_start.value) == 1, (
                            f"Frame {f_idx}: expected dout_start=1 on first output cycle (cycle={self.cycle})"
                        )
                        start_cyc = self.cycle
                    else:
                        assert int(self.dut.dout_start.value) == 0, (
                            f"Frame {f_idx}: unexpected dout_start=1 at beat {cap}/{self.cfg.bank_depth}"
                        )
                        if not prev_vld:
                            continuous = False

                    r_l, i_l = self.rm.unpack_lanes_int(int(self.dut.dout.value))
                    re_4[:, cap] = r_l
                    im_4[:, cap] = i_l
                    cap += 1
                    end_cyc = self.cycle
                    prev_vld = True
                else:
                    if cap > 0:
                        prev_vld = False

            frames.append(
                CapturedFrame(
                    re_int=re_4.flatten(order="F"),
                    im_int=im_4.flatten(order="F"),
                    start_cycle=start_cyc,
                    end_cycle=end_cyc,
                    continuous=continuous,
                    ovflo_stg_mask=self._ovflo_stg_acc,
                    any_ovflo=self._any_ovflo_acc,
                )
            )
        return frames
