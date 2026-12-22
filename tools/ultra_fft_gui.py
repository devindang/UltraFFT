#!/usr/bin/env python3
"""
UltraFFT IP Configurator GUI (Xilinx Vivado Customize-IP Style)
===============================================================
Authors: Devin & Gemini

Visual IP customization tool modeled after AMD/Xilinx Vivado's
"Customize IP — Fast Fourier Transform v9.1" dialog:
  - Left Pane : Live IP Symbol diagram, Latency & Throughput details,
                FPGA Resource Estimates (BRAM / DSP48 / LUT / FF), Port Table
  - Right Pane: Tabbed Configuration / Implementation / Generation controls
  - Action Bar: Invokes rtl/rtl_generator/top.py to generate SystemVerilog RTL
                and optionally runs Verilator -Wall lint verification.

Usage:
    python3 tools/ultra_fft_gui.py
    QT_QPA_PLATFORM=offscreen python3 tools/ultra_fft_gui.py --self-test
"""

import math
import os
import shutil
import subprocess
import sys

from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPalette, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

# Resolve project paths
TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(TOOLS_DIR)
GEN_DIR = os.path.join(ROOT_DIR, "rtl", "rtl_generator")
GEN_SCRIPT = os.path.join(GEN_DIR, "top.py")
DEFAULT_OUT_DIR = os.path.join(ROOT_DIR, "rtl")

if GEN_DIR not in sys.path:
    sys.path.insert(0, GEN_DIR)

from gen_ultra_fft_bit_rev import _compute_bit_rev_rd_sign


# =============================================================================
# Analytical IP Metrics: Latency, Throughput, Port Schema, FPGA Resources
# =============================================================================
def _estimate_bram18_for_mem(depth: int, width: int) -> int:
    """Estimate Xilinx 18Kb BRAM blocks for a memory of (depth x width).

    Xilinx RAMB18E1/E2 native geometries:
      <= 512  deep -> up to 36 bits wide per BRAM18
      <= 1024 deep -> up to 18 bits wide per BRAM18
      <= 2048 deep -> up to  9 bits wide per BRAM18
      <= 4096 deep -> up to  4 bits wide per BRAM18
      <= 8192 deep -> up to  2 bits wide per BRAM18
      <=16384 deep -> up to  1 bit  wide per BRAM18
    Memories with total bits <= 2048 are tiny (usually LUTRAM), still report min 1 if BRAM forced.
    """
    if depth <= 0 or width <= 0:
        return 0
    if depth <= 512:
        return math.ceil(width / 36)
    if depth <= 1024:
        return math.ceil(width / 18)
    if depth <= 2048:
        return math.ceil(width / 9)
    if depth <= 4096:
        return math.ceil(width / 4)
    if depth <= 8192:
        return math.ceil(width / 2)
    return math.ceil(depth / 16384) * width


def compute_ip_metrics(cfg: dict) -> dict:
    """Compute exact latency, throughput, port list, and analytical FPGA resource estimates."""
    n = cfg["fft_point"]
    dw = cfg["data_width"]
    tw = cfg["tw_width"]
    en_rev = cfg["enable_bit_rev"]
    fclk = cfg["clk_mhz"]

    fft_w = int(math.log2(n))
    num_stages = fft_w // 2
    bank_depth = n // 4
    cnt_w = int(math.log2(bank_depth))
    cnt_max = bank_depth - 1

    # Exact RD_SIGN per stage (matches gen_ultra_fft_commutator.py)
    rd_signs = [min(3 << (cnt_w - 2 * (1 if s == 0 else s)), cnt_max) for s in range(num_stages)]
    rev_rd = _compute_bit_rev_rd_sign(n)

    lat_no_rev = 1 + sum(rd_signs) + (num_stages - 1) * 12 + 9 + 1
    lat_total = lat_no_rev + (rev_rd + 6 if en_rev else 0)
    lat_us = lat_total / fclk if fclk > 0 else 0.0
    frame_us = bank_depth / fclk if fclk > 0 else 0.0
    throughput_msps = 4.0 * fclk

    # Internal widths (matches gen_ultra_fft_butterfly.py)
    bus_w = dw * 2
    flat_w = bus_w * 4
    sum_w = dw + 2
    prod_w = sum_w + tw + 1
    tw_frac = tw - 2

    # FPGA Resource Estimates (Xilinx 7-Series / UltraScale+ analytical model)
    # 1) Commutator ping-pong RAMs: num_stages * 4 banks * (2 * bank_depth) x (2 * dw)
    comm_mem_depth = 2 * bank_depth
    bram18_per_comm_bank = _estimate_bram18_for_mem(comm_mem_depth, bus_w)
    comm_bram18 = num_stages * 4 * bram18_per_comm_bank

    # 2) Bit-rev ping-pong RAMs: 4 banks * (2 * bank_depth) x (2 * dw)
    rev_bram18 = (4 * bram18_per_comm_bank) if en_rev else 0

    # 3) Twiddle ROMs: (num_stages - 1) stages * 3 ROMs * bank_depth x (2 * tw)
    bram18_per_tw_rom = _estimate_bram18_for_mem(bank_depth, 2 * tw)
    tw_bram18 = (num_stages - 1) * 3 * bram18_per_tw_rom

    total_bram18 = comm_bram18 + rev_bram18 + tw_bram18
    total_bram36 = total_bram18 / 2.0

    # 4) DSP48 slices: stages 0..M-2 each have 3 complex multipliers x 4 real multiplies = 12 multiplies.
    #    Stage M-1 has constant TW_UNITY = 1 + 0j, which synthesis constant-folds to 0 DSPs.
    #    Xilinx DSP48E2 natively handles 27x18 signed; wider operands require multiple DSPs per multiply.
    dsp_per_real_mul = math.ceil(sum_w / 25) * math.ceil(tw / 18)
    btf_dsp = max(0, num_stages - 1) * 3 * 4 * dsp_per_real_mul

    # 5) Analytical LUT & FF estimates
    #    Per stage: commutator muxes + address gen + butterfly add/sub + round/sat
    comm_luts = num_stages * (4 * bus_w * 2 + 120)
    rev_luts = (4 * bus_w * 2 + 120) if en_rev else 0
    btf_luts = num_stages * (8 * sum_w + 8 * (dw + 18) + 160)
    tw_luts = (num_stages - 1) * 3 * (2 * tw + 40)
    total_luts = comm_luts + rev_luts + btf_luts + tw_luts

    comm_ffs = num_stages * (4 * bus_w * 4 + 8 * cnt_w + 64)
    rev_ffs = (4 * bus_w * 4 + 8 * cnt_w + 64) if en_rev else 0
    btf_ffs = num_stages * (8 * sum_w + 6 * prod_w + 4 * bus_w + 6 * tw + 32)
    tw_ffs = (num_stages - 1) * 3 * (4 * tw + 16)
    io_ffs = 2 * flat_w + 16
    total_ffs = comm_ffs + rev_ffs + btf_ffs + tw_ffs + io_ffs

    # Dynamic Port List
    ports = [
        ("clk", "input", 1, "System clock (rising edge)"),
        ("rst", "input", 1, "Synchronous reset (active-high)"),
        ("din", "input", flat_w, f"4-lane packed complex input {{L3..L0}}, each {{Im[{dw-1}:0], Re[{dw-1}:0]}}"),
        ("din_vld", "input", 1, f"Input valid ({bank_depth} continuous cycles per frame)"),
        ("din_start", "input", 1, "Input frame start pulse (beat 0)"),
        ("cfg_scale", "input", 2 * num_stages, f"Per-stage 2-bit right shift: stage s uses [2*s +: 2]"),
        ("dout", "output", flat_w, f"4-lane packed complex output ({'natural order' if en_rev else 'radix-4 digit-reversed'})"),
        ("dout_vld", "output", 1, f"Output valid ({bank_depth} continuous cycles per frame)"),
        ("dout_start", "output", 1, "Output frame start pulse (aligned with beat 0)"),
        ("sts_ovflo_stg", "output", num_stages, "Per-stage saturation overflow indicator"),
        ("sts_ovflo", "output", 1, "Combined global overflow flag (|sts_ovflo_stg)"),
    ]

    return {
        "fft_point": n,
        "num_stages": num_stages,
        "bank_depth": bank_depth,
        "cnt_width": cnt_w,
        "rd_signs": rd_signs,
        "rev_rd_sign": rev_rd,
        "lat_no_rev": lat_no_rev,
        "lat_total": lat_total,
        "lat_us": lat_us,
        "frame_us": frame_us,
        "throughput_msps": throughput_msps,
        "bus_width": bus_w,
        "flat_width": flat_w,
        "sum_width": sum_w,
        "prod_width": prod_w,
        "tw_frac": tw_frac,
        "comm_bram18": comm_bram18,
        "rev_bram18": rev_bram18,
        "tw_bram18": tw_bram18,
        "total_bram18": total_bram18,
        "total_bram36": total_bram36,
        "dsp48": btf_dsp,
        "luts": total_luts,
        "ffs": total_ffs,
        "ports": ports,
    }


# =============================================================================
# Vivado-Style Live IP Symbol Canvas Widget
# =============================================================================
class IPSymbolWidget(QWidget):
    """Custom QPainter widget rendering a Xilinx Vivado-style IP block symbol."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(340, 380)
        self.cfg = {}
        self.metrics = {}

    def update_data(self, cfg: dict, metrics: dict):
        self.cfg = cfg
        self.metrics = metrics
        self.update()

    def paintEvent(self, event):
        if not self.metrics:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        w, h = self.width(), self.height()

        # Subtle Vivado schematic grid background
        p.fillRect(0, 0, w, h, QColor("#F8FAFC"))
        grid_pen = QPen(QColor("#E5EBF1"), 1)
        p.setPen(grid_pen)
        step = 20
        for gx in range(0, w, step):
            p.drawLine(gx, 0, gx, h)
        for gy in range(0, h, step):
            p.drawLine(0, gy, w, gy)

        # Central IP Block Box
        margin_x = max(62, int(w * 0.14))
        margin_y = 22
        box_w = max(210, w - 2 * margin_x)
        box_h = max(290, h - 2 * margin_y)
        bx = (w - box_w) // 2
        by = (h - box_h) // 2

        # Drop shadow
        shadow_path = QPainterPath()
        shadow_path.addRoundedRect(QRectF(bx + 3, by + 4, box_w, box_h), 8, 8)
        p.fillPath(shadow_path, QColor(15, 23, 42, 22))

        # Main block body
        body_path = QPainterPath()
        body_path.addRoundedRect(QRectF(bx, by, box_w, box_h), 8, 8)
        p.fillPath(body_path, QColor("#FFFFFF"))

        # Vivado-style top blue header banner inside box
        header_h = 52
        header_path = QPainterPath()
        header_path.addRoundedRect(QRectF(bx, by, box_w, header_h), 8, 8)
        # Flatten bottom corners of header
        header_rect = QRectF(bx, by + header_h - 10, box_w, 10)
        p.fillPath(header_path, QColor("#1E3A5F"))
        p.fillRect(header_rect, QColor("#1E3A5F"))

        # Border outline
        p.setPen(QPen(QColor("#1E3A5F"), 2))
        p.drawPath(body_path)

        # Title text inside header
        p.setPen(QColor("#FFFFFF"))
        p.setFont(QFont("Sans Serif", 11, QFont.Bold))
        p.drawText(QRectF(bx, by + 6, box_w, 22), Qt.AlignCenter, "UltraFFT  v1.0")
        p.setPen(QColor("#CBD5E1"))
        p.setFont(QFont("Sans Serif", 8))
        n = self.metrics["fft_point"]
        en_rev = self.cfg.get("enable_bit_rev", True)
        sub = f"N={n}  |  4-Way R4 DIF  |  {'Natural' if en_rev else 'Digit-Rev'}"
        p.drawText(QRectF(bx + 4, by + 28, box_w - 8, 18), Qt.AlignCenter, sub)

        # Separate input and output pins
        in_ports = [pt for pt in self.metrics["ports"] if pt[1] == "input"]
        out_ports = [pt for pt in self.metrics["ports"] if pt[1] == "output"]

        pin_top = by + header_h + 24
        pin_bottom = by + box_h - 68
        pin_area_h = max(120, pin_bottom - pin_top)

        def pin_color(name: str, width: int) -> QColor:
            if name in ("clk", "rst"):
                return QColor("#64748B")
            if "cfg_" in name:
                return QColor("#D97706")
            if "sts_" in name:
                return QColor("#DC2626")
            if width > 1:
                return QColor("#0284C7")
            return QColor("#0F766E")

        # Draw Input Pins (Left side)
        n_in = len(in_ports)
        for i, (name, _, width, _) in enumerate(in_ports):
            py = pin_top + int(pin_area_h * (i + 0.5) / max(1, n_in))
            col = pin_color(name, width)
            stub_len = 28
            line_w = 2.6 if width > 1 else 1.4
            p.setPen(QPen(col, line_w))
            p.drawLine(bx - stub_len, py, bx, py)

            # Bus diagonal slash + width label outside
            if width > 1:
                mx = bx - stub_len // 2
                p.setPen(QPen(col, 1.3))
                p.drawLine(mx - 4, py + 5, mx + 4, py - 5)
                p.setFont(QFont("Monospace", 7))
                p.setPen(QColor("#475569"))
                p.drawText(QRectF(bx - stub_len - 28, py - 14, 42, 12), Qt.AlignRight, f"[{width-1}:0]")

            # Clock triangle icon on box edge
            if name == "clk":
                tri = QPolygonF()
                tri.append(QRectF(bx, py - 5, 1, 1).topLeft())
                tri.append(QRectF(bx + 8, py, 1, 1).topLeft())
                tri.append(QRectF(bx, py + 5, 1, 1).topLeft())
                p.setPen(QPen(QColor("#1E3A5F"), 1.3))
                p.drawPolyline(tri)
                lbl_x = bx + 11
            else:
                p.setBrush(QBrush(col))
                p.setPen(Qt.NoPen)
                p.drawEllipse(bx - 3, py - 3, 6, 6)
                lbl_x = bx + 8

            # Port name inside box
            p.setPen(QColor("#0F172A"))
            p.setFont(QFont("Monospace", 8, QFont.Bold if width > 1 else QFont.Normal))
            lbl = f"{name}[{width-1}:0]" if width > 1 else name
            p.drawText(QRectF(lbl_x, py - 9, box_w // 2 + 12, 18), Qt.AlignVCenter | Qt.AlignLeft, lbl)

        # Draw Output Pins (Right side)
        n_out = len(out_ports)
        for i, (name, _, width, _) in enumerate(out_ports):
            py = pin_top + int(pin_area_h * (i + 0.5) / max(1, n_out))
            col = pin_color(name, width)
            stub_len = 28
            line_w = 2.6 if width > 1 else 1.4
            p.setPen(QPen(col, line_w))
            p.drawLine(bx + box_w, py, bx + box_w + stub_len, py)

            if width > 1:
                mx = bx + box_w + stub_len // 2
                p.setPen(QPen(col, 1.3))
                p.drawLine(mx - 4, py + 5, mx + 4, py - 5)
                p.setFont(QFont("Monospace", 7))
                p.setPen(QColor("#475569"))
                p.drawText(QRectF(bx + box_w + 8, py - 14, 48, 12), Qt.AlignLeft, f"[{width-1}:0]")

            p.setBrush(QBrush(col))
            p.setPen(Qt.NoPen)
            p.drawEllipse(bx + box_w - 3, py - 3, 6, 6)

            p.setPen(QColor("#0F172A"))
            p.setFont(QFont("Monospace", 8, QFont.Bold if width > 1 else QFont.Normal))
            lbl = f"{name}[{width-1}:0]" if width > 1 else name
            p.drawText(
                QRectF(bx + box_w // 2 - 14, py - 9, box_w // 2 + 6, 18),
                Qt.AlignVCenter | Qt.AlignRight,
                lbl,
            )

        # Bottom summary pill inside IP symbol (like Vivado Latency/Throughput badge)
        badge_rect = QRectF(bx + 10, by + box_h - 54, box_w - 20, 44)
        badge_path = QPainterPath()
        badge_path.addRoundedRect(badge_rect, 6, 6)
        p.setBrush(Qt.NoBrush)
        p.fillPath(badge_path, QColor("#EFF6FF"))
        p.setPen(QPen(QColor("#93C5FD"), 1.2))
        p.drawPath(badge_path)

        p.setPen(QColor("#1E3A5F"))
        p.setFont(QFont("Monospace", 8, QFont.Bold))
        line1 = f"Latency: {self.metrics['lat_total']:,} cyc ({self.metrics['lat_us']:.2f} us)"
        line2 = (
            f"{self.metrics['throughput_msps']:.1f} MSPS | "
            f"BRAM36: {self.metrics['total_bram36']:.0f} | DSP: {self.metrics['dsp48']}"
        )
        p.drawText(QRectF(badge_rect.x() + 4, badge_rect.y() + 4, badge_rect.width() - 8, 18), Qt.AlignCenter, line1)
        p.setFont(QFont("Monospace", 8))
        p.setPen(QColor("#334155"))
        p.drawText(QRectF(badge_rect.x() + 4, badge_rect.y() + 22, badge_rect.width() - 8, 18), Qt.AlignCenter, line2)


# =============================================================================
# Main Window — Vivado Customize IP Dialog
# =============================================================================
class UltraFFTConfigurator(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Customize IP — UltraFFT (v1.0)")
        self.resize(1300, 780)
        self._scale_combos = []
        self._updating_scale_ui = False

        self._apply_vivado_style()
        self._build_ui()
        self._reset_defaults()

    def _apply_vivado_style(self):
        # Force consistent Fusion light palette so dark OS themes (KDE/GTK) never
        # bleed black backgrounds / white text into tables, spinboxes, or combo boxes.
        app = QApplication.instance()
        if app is not None:
            app.setStyle("Fusion")
            pal = QPalette()
            pal.setColor(QPalette.Window, QColor("#F1F5F9"))
            pal.setColor(QPalette.WindowText, QColor("#0F172A"))
            pal.setColor(QPalette.Base, QColor("#FFFFFF"))
            pal.setColor(QPalette.AlternateBase, QColor("#F8FAFC"))
            pal.setColor(QPalette.ToolTipBase, QColor("#FFFFFF"))
            pal.setColor(QPalette.ToolTipText, QColor("#0F172A"))
            pal.setColor(QPalette.Text, QColor("#0F172A"))
            pal.setColor(QPalette.Button, QColor("#FFFFFF"))
            pal.setColor(QPalette.ButtonText, QColor("#0F172A"))
            pal.setColor(QPalette.BrightText, QColor("#DC2626"))
            pal.setColor(QPalette.Highlight, QColor("#0284C7"))
            pal.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
            pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#94A3B8"))
            pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#94A3B8"))
            app.setPalette(pal)

        self.setStyleSheet("""
            QMainWindow {
                background-color: #F1F5F9;
                color: #0F172A;
            }
            QWidget {
                color: #0F172A;
                font-family: "Sans Serif";
                font-size: 12px;
            }
            QLabel {
                background: transparent;
                color: #1E293B;
            }
            QGroupBox {
                font-weight: bold;
                color: #1E3A5F;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                margin-top: 12px;
                padding: 12px 10px 10px 10px;
                background-color: #FFFFFF;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 10px;
                padding: 0 6px;
                color: #1E3A5F;
                background-color: #FFFFFF;
            }
            QTabWidget::pane {
                border: 1px solid #CBD5E1;
                border-radius: 4px;
                background: #FFFFFF;
                top: -1px;
            }
            QTabBar::tab {
                background: #E2E8F0;
                color: #334155;
                padding: 8px 20px;
                min-height: 22px;
                margin-right: 3px;
                border: 1px solid #CBD5E1;
                border-bottom: none;
                border-top-left-radius: 5px;
                border-top-right-radius: 5px;
            }
            QTabBar::tab:hover {
                background: #EEF2F6;
                color: #0F172A;
            }
            QTabBar::tab:selected {
                background: #FFFFFF;
                color: #0F2942;
                border: 1px solid #CBD5E1;
                border-bottom: 2px solid #0284C7;
            }
            QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 4px;
                padding: 4px 8px;
                min-height: 22px;
                selection-background-color: #0284C7;
                selection-color: #FFFFFF;
            }
            QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
                border: 1px solid #0284C7;
            }
            QLineEdit:read-only {
                background-color: #F8FAFC;
                color: #334155;
            }
            QComboBox QAbstractItemView {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                selection-background-color: #E0F2FE;
                selection-color: #0F2942;
            }
            QRadioButton, QCheckBox {
                background: transparent;
                color: #1E293B;
                spacing: 6px;
                padding: 2px 0;
            }
            QPushButton {
                padding: 6px 14px;
                border-radius: 4px;
                border: 1px solid #94A3B8;
                background-color: #FFFFFF;
                color: #1E293B;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #F1F5F9;
                border-color: #64748B;
            }
            QPushButton#generateBtn {
                background-color: #0284C7;
                color: #FFFFFF;
                border: 1px solid #0369A1;
                padding: 7px 22px;
                font-size: 13px;
            }
            QPushButton#generateBtn:hover {
                background-color: #0369A1;
            }
            QTableWidget {
                background-color: #FFFFFF;
                alternate-background-color: #F8FAFC;
                color: #0F172A;
                gridline-color: #E2E8F0;
                border: 1px solid #CBD5E1;
                selection-background-color: #E0F2FE;
                selection-color: #0F2942;
                font-size: 12px;
            }
            QTableWidget::item {
                padding: 4px 6px;
                color: #0F172A;
            }
            QHeaderView::section {
                background-color: #F1F5F9;
                color: #1E293B;
                font-weight: bold;
                padding: 6px;
                border: none;
                border-bottom: 1px solid #CBD5E1;
                border-right: 1px solid #E2E8F0;
            }
            QPlainTextEdit {
                background-color: #F8FAFC;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 4px;
                font-family: monospace;
                font-size: 12px;
                padding: 6px;
            }
            QSplitter::handle {
                background-color: #CBD5E1;
            }
        """)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_lay = QVBoxLayout(central)
        root_lay.setContentsMargins(10, 10, 10, 10)
        root_lay.setSpacing(8)

        # ---- Top Vivado Banner ----
        banner = QFrame()
        banner.setObjectName("topBanner")
        banner.setStyleSheet(
            "QFrame#topBanner { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            "stop:0 #0F2942, stop:1 #1E4976); border-radius: 6px; }"
        )
        b_lay = QHBoxLayout(banner)
        b_lay.setContentsMargins(16, 10, 16, 10)

        title_col = QVBoxLayout()
        lbl_title = QLabel("UltraFFT (v1.0) — IP Customization")
        lbl_title.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: bold;")
        lbl_sub = QLabel("4-Way Parallel Radix-4 Pipelined Streaming FFT  |  Authors: Devin & Gemini")
        lbl_sub.setStyleSheet("color: #BAE6FD; font-size: 11px;")
        title_col.addWidget(lbl_title)
        title_col.addWidget(lbl_sub)
        b_lay.addLayout(title_col)
        b_lay.addStretch()

        comp_lbl = QLabel("Top Module:")
        comp_lbl.setStyleSheet("color: #E2E8F0; font-weight: bold;")
        comp_val = QLineEdit("ultra_fft_top")
        comp_val.setReadOnly(True)
        comp_val.setFixedWidth(150)
        comp_val.setStyleSheet("background: #FFFFFF; color: #0F172A; padding: 4px 8px; border-radius: 4px;")
        b_lay.addWidget(comp_lbl)
        b_lay.addWidget(comp_val)
        root_lay.addWidget(banner)

        # ---- Main Left / Right Splitter ----
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(6)

        # ================= LEFT PANE: IP Symbol + Details + Resources =================
        tab_font = QFont("Sans Serif", 9, QFont.DemiBold)
        left_tabs = QTabWidget()
        left_tabs.setElideMode(Qt.ElideNone)
        left_tabs.setUsesScrollButtons(False)
        left_tabs.tabBar().setExpanding(False)
        left_tabs.tabBar().setFont(tab_font)
        self.left_tabs = left_tabs

        # Left Tab 1: IP Symbol
        self.symbol_widget = IPSymbolWidget()
        left_tabs.addTab(self.symbol_widget, "IP Symbol")

        # Left Tab 2: Implementation Details & Latency
        details_page = QWidget()
        det_lay = QVBoxLayout(details_page)
        det_lay.setContentsMargins(8, 8, 8, 8)
        self.details_table = QTableWidget(0, 2)
        self.details_table.setAlternatingRowColors(True)
        self.details_table.setHorizontalHeaderLabels(["Property", "Value"])
        self.details_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.details_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.details_table.verticalHeader().setVisible(False)
        self.details_table.setEditTriggers(QTableWidget.NoEditTriggers)
        det_lay.addWidget(self.details_table)
        left_tabs.addTab(details_page, "Details")

        # Left Tab 3: Resource Estimates
        res_page = QWidget()
        res_lay = QVBoxLayout(res_page)
        res_lay.setContentsMargins(8, 8, 8, 8)
        self.res_table = QTableWidget(0, 5)
        self.res_table.setAlternatingRowColors(True)
        self.res_table.setHorizontalHeaderLabels(["Sub-Block", "BRAM36", "BRAM18", "DSP48", "Est. LUT / FF"])
        self.res_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in range(1, 5):
            self.res_table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.res_table.verticalHeader().setVisible(False)
        self.res_table.setEditTriggers(QTableWidget.NoEditTriggers)
        res_lay.addWidget(self.res_table)
        res_note = QLabel(
            "Note: Analytical FPGA estimate for Xilinx 7-Series / UltraScale+ "
            "(2x ping-pong SDP BRAMs per commutator/bit-rev bank, 3 quarter-wave ROMs on stages 0..M-2, "
            "stage M-1 ROM bypassed, 12 real multipliers/stage). Run Vivado synth_design for exact sign-off."
        )
        res_note.setWordWrap(True)
        res_note.setStyleSheet("color: #64748B; font-size: 11px; padding: 4px;")
        res_lay.addWidget(res_note)
        left_tabs.addTab(res_page, "Resources")

        # Left Tab 4: Ports Table
        ports_page = QWidget()
        ports_lay = QVBoxLayout(ports_page)
        ports_lay.setContentsMargins(8, 8, 8, 8)
        self.ports_table = QTableWidget(0, 4)
        self.ports_table.setAlternatingRowColors(True)
        self.ports_table.setHorizontalHeaderLabels(["Port", "Dir", "Width", "Description"])
        self.ports_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.ports_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.ports_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.ports_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.ports_table.verticalHeader().setVisible(False)
        self.ports_table.setEditTriggers(QTableWidget.NoEditTriggers)
        ports_lay.addWidget(self.ports_table)
        left_tabs.addTab(ports_page, "Ports")

        splitter.addWidget(left_tabs)

        # ================= RIGHT PANE: Configuration Tabs =================
        right_tabs = QTabWidget()
        right_tabs.setElideMode(Qt.ElideNone)
        right_tabs.setUsesScrollButtons(False)
        right_tabs.tabBar().setExpanding(False)
        right_tabs.tabBar().setFont(tab_font)
        self.right_tabs = right_tabs

        # ---- Right Tab 1: Configuration ----
        cfg_page = QWidget()
        cfg_lay = QVBoxLayout(cfg_page)
        cfg_lay.setContentsMargins(12, 12, 12, 12)
        cfg_lay.setSpacing(12)

        grp_basic = QGroupBox("Transform Parameters")
        form_basic = QFormLayout(grp_basic)
        form_basic.setSpacing(10)

        self.cmb_fft_point = QComboBox()
        for pts in (16, 64, 256, 1024, 4096, 16384):
            self.cmb_fft_point.addItem(f"{pts}  (4^{int(math.log2(pts))//2})", pts)
        self.cmb_fft_point.currentIndexChanged.connect(self._on_fft_point_changed)
        form_basic.addRow("Transform Length (FFT_POINT):", self.cmb_fft_point)

        clk_row = QHBoxLayout()
        self.spn_clk = QDoubleSpinBox()
        self.spn_clk.setRange(1.0, 1000.0)
        self.spn_clk.setDecimals(2)
        self.spn_clk.setSuffix(" MHz")
        self.spn_clk.valueChanged.connect(self._refresh_all)
        clk_row.addWidget(self.spn_clk)
        for preset in (122.88, 184.32, 250.0):
            btn_p = QPushButton(f"{preset}")
            btn_p.setFixedWidth(64)
            btn_p.clicked.connect(lambda _, v=preset: self.spn_clk.setValue(v))
            clk_row.addWidget(btn_p)
        clk_row.addStretch()
        form_basic.addRow("Target Clock Frequency:", clk_row)

        cfg_lay.addWidget(grp_basic)

        grp_order = QGroupBox("Output Ordering (ENABLE_BIT_REV)")
        ord_lay = QVBoxLayout(grp_order)
        self.rad_natural = QRadioButton("Natural Order (ENABLE_BIT_REV = 1)  — includes radix-4 digit-reversal stage")
        self.rad_bitrev = QRadioButton("Digit-Reversed Order (ENABLE_BIT_REV = 0)  — bypass bit-rev, saves latency && BRAM")
        self.grp_ord_btns = QButtonGroup(self)
        self.grp_ord_btns.addButton(self.rad_natural)
        self.grp_ord_btns.addButton(self.rad_bitrev)
        self.rad_natural.toggled.connect(self._refresh_all)
        ord_lay.addWidget(self.rad_natural)
        ord_lay.addWidget(self.rad_bitrev)
        cfg_lay.addWidget(grp_order)

        grp_arch = QGroupBox("Architecture Summary")
        arch_lay = QVBoxLayout(grp_arch)
        self.lbl_arch_summary = QLabel()
        self.lbl_arch_summary.setWordWrap(True)
        self.lbl_arch_summary.setStyleSheet("color: #334155; font-size: 12px; line-height: 1.5;")
        arch_lay.addWidget(self.lbl_arch_summary)
        cfg_lay.addWidget(grp_arch)
        cfg_lay.addStretch()

        right_tabs.addTab(cfg_page, "Configuration")

        # ---- Right Tab 2: Implementation ----
        impl_page = QWidget()
        impl_lay = QVBoxLayout(impl_page)
        impl_lay.setContentsMargins(12, 12, 12, 12)
        impl_lay.setSpacing(12)

        grp_prec = QGroupBox("Data && Phase Factor Precision")
        form_prec = QFormLayout(grp_prec)
        form_prec.setSpacing(10)

        dw_row = QHBoxLayout()
        self.spn_data_w = QSpinBox()
        self.spn_data_w.setRange(4, 32)
        self.spn_data_w.setSuffix(" bits")
        self.spn_data_w.valueChanged.connect(self._on_data_width_changed)
        self.lbl_data_fmt = QLabel()
        self.lbl_data_fmt.setStyleSheet("color: #0369A1; font-family: monospace;")
        dw_row.addWidget(self.spn_data_w)
        dw_row.addWidget(self.lbl_data_fmt)
        dw_row.addStretch()
        form_prec.addRow("Input / Output Width (DATA_WIDTH):", dw_row)

        fl_row = QHBoxLayout()
        self.spn_frac = QSpinBox()
        self.spn_frac.setRange(0, 31)
        self.spn_frac.setSuffix(" bits")
        self.spn_frac.valueChanged.connect(self._refresh_all)
        self.lbl_frac_note = QLabel("(for reference model / range preview)")
        self.lbl_frac_note.setStyleSheet("color: #64748B; font-size: 11px;")
        fl_row.addWidget(self.spn_frac)
        fl_row.addWidget(self.lbl_frac_note)
        fl_row.addStretch()
        form_prec.addRow("Reference Fractional Bits (FRAC_LEN):", fl_row)

        tw_row = QHBoxLayout()
        self.spn_tw_w = QSpinBox()
        self.spn_tw_w.setRange(4, 32)
        self.spn_tw_w.setSuffix(" bits")
        self.spn_tw_w.valueChanged.connect(self._refresh_all)
        self.lbl_tw_fmt = QLabel()
        self.lbl_tw_fmt.setStyleSheet("color: #0369A1; font-family: monospace;")
        tw_row.addWidget(self.spn_tw_w)
        tw_row.addWidget(self.lbl_tw_fmt)
        tw_row.addStretch()
        form_prec.addRow("Phase Factor Width (TW_WIDTH):", tw_row)

        impl_lay.addWidget(grp_prec)

        grp_rnd = QGroupBox("Rounding Mode (ROUND_MODE)")
        rnd_lay = QVBoxLayout(grp_rnd)
        self.rad_conv = QRadioButton("CONVERGENT — Convergent Rounding to Even (Recommended, unbiased, matches Xilinx FFT v9.1)")
        self.rad_half = QRadioButton("HALF_UP — Round Half Up (+0.5 LSB bias)")
        self.rad_trunc = QRadioButton("TRUNCATE — Arithmetic Right Shift Truncation (lowest LUT cost)")
        self.grp_rnd_btns = QButtonGroup(self)
        for rb in (self.rad_conv, self.rad_half, self.rad_trunc):
            self.grp_rnd_btns.addButton(rb)
            rb.toggled.connect(self._refresh_all)
            rnd_lay.addWidget(rb)
        impl_lay.addWidget(grp_rnd)

        grp_scl = QGroupBox("Runtime Scaling Schedule Helper (cfg_scale)")
        scl_lay = QVBoxLayout(grp_scl)
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset:"))
        self.cmb_scale_preset = QComboBox()
        self.cmb_scale_preset.addItems([
            "Unitary 1/sqrt(N)  ([01] per stage — OFDM / Gaussian)",
            "Conservative 1/N   ([10] per stage — Overflow-Free)",
            "Unscaled           ([00] per stage — Impulse)",
            "Custom",
        ])
        self.cmb_scale_preset.currentIndexChanged.connect(self._on_scale_preset_changed)
        preset_row.addWidget(self.cmb_scale_preset)
        preset_row.addStretch()
        scl_lay.addLayout(preset_row)

        self.scale_grid_widget = QWidget()
        self.scale_grid = QGridLayout(self.scale_grid_widget)
        self.scale_grid.setContentsMargins(0, 4, 0, 4)
        scl_lay.addWidget(self.scale_grid_widget)

        scl_out_row = QHBoxLayout()
        self.lbl_scale_hex = QLabel()
        self.lbl_scale_hex.setStyleSheet(
            "background: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 4px; "
            "padding: 5px 8px; font-family: monospace; font-weight: bold; color: #0F172A;"
        )
        btn_copy_scl = QPushButton("Copy")
        btn_copy_scl.setFixedWidth(64)
        btn_copy_scl.clicked.connect(self._copy_scale_literal)
        scl_out_row.addWidget(self.lbl_scale_hex, 1)
        scl_out_row.addWidget(btn_copy_scl)
        scl_lay.addLayout(scl_out_row)

        impl_lay.addWidget(grp_scl)
        impl_lay.addStretch()

        right_tabs.addTab(impl_page, "Implementation")

        # ---- Right Tab 3: Generation ----
        gen_page = QWidget()
        gen_lay = QVBoxLayout(gen_page)
        gen_lay.setContentsMargins(12, 12, 12, 12)
        gen_lay.setSpacing(10)

        grp_out = QGroupBox("Output && Post-Generation Check")
        out_form = QFormLayout(grp_out)

        dir_row = QHBoxLayout()
        self.edt_out_dir = QLineEdit(DEFAULT_OUT_DIR)
        self.edt_out_dir.textChanged.connect(self._refresh_all)
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_out_dir)
        dir_row.addWidget(self.edt_out_dir)
        dir_row.addWidget(btn_browse)
        out_form.addRow("Output Directory:", dir_row)

        self.chk_lint = QCheckBox("Run Verilator --lint-only -Wall verification after generating RTL")
        self.chk_lint.setChecked(shutil.which("verilator") is not None)
        out_form.addRow("", self.chk_lint)
        gen_lay.addWidget(grp_out)

        grp_cmd = QGroupBox("Generator CLI Command Preview")
        cmd_lay = QVBoxLayout(grp_cmd)
        self.edt_cmd_preview = QLineEdit()
        self.edt_cmd_preview.setReadOnly(True)
        self.edt_cmd_preview.setStyleSheet("font-family: monospace; background: #F8FAFC; padding: 5px;")
        cmd_lay.addWidget(self.edt_cmd_preview)
        gen_lay.addWidget(grp_cmd)

        grp_log = QGroupBox("Generation Log")
        log_lay = QVBoxLayout(grp_log)
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setStyleSheet(
            "background-color: #F8FAFC; color: #0F172A; border: 1px solid #CBD5E1; "
            "font-family: monospace; font-size: 12px; padding: 6px;"
        )
        log_lay.addWidget(self.txt_log)
        gen_lay.addWidget(grp_log, 1)

        right_tabs.addTab(gen_page, "Generation")

        splitter.addWidget(right_tabs)
        splitter.setSizes([560, 720])
        root_lay.addWidget(splitter, 1)

        # ---- Bottom Action Bar ----
        bar = QHBoxLayout()
        btn_reset = QPushButton("Reset Defaults")
        btn_reset.clicked.connect(self._reset_defaults)
        bar.addWidget(btn_reset)
        bar.addStretch()

        self.btn_generate = QPushButton("Generate IP")
        self.btn_generate.setObjectName("generateBtn")
        self.btn_generate.clicked.connect(self._on_generate_clicked)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.close)
        bar.addWidget(self.btn_generate)
        bar.addWidget(btn_close)
        root_lay.addLayout(bar)

    # -------------------------------------------------------------------------
    # State Helpers
    # -------------------------------------------------------------------------
    def _reset_defaults(self):
        idx = self.cmb_fft_point.findData(16384)
        self.cmb_fft_point.setCurrentIndex(idx)
        self.spn_clk.setValue(184.32)
        self.rad_natural.setChecked(True)
        self.spn_data_w.setValue(16)
        self.spn_frac.setValue(12)
        self.spn_tw_w.setValue(16)
        self.rad_conv.setChecked(True)
        self.cmb_scale_preset.setCurrentIndex(0)
        self.edt_out_dir.setText(DEFAULT_OUT_DIR)
        self._rebuild_scale_combos(preset_val=1)
        self._refresh_all()

    def get_config(self) -> dict:
        if self.rad_conv.isChecked():
            rmode = "CONVERGENT"
        elif self.rad_half.isChecked():
            rmode = "HALF_UP"
        else:
            rmode = "TRUNCATE"
        return {
            "fft_point": int(self.cmb_fft_point.currentData()),
            "clk_mhz": float(self.spn_clk.value()),
            "enable_bit_rev": bool(self.rad_natural.isChecked()),
            "data_width": int(self.spn_data_w.value()),
            "frac_len": int(self.spn_frac.value()),
            "tw_width": int(self.spn_tw_w.value()),
            "round_mode": rmode,
            "out_dir": self.edt_out_dir.text().strip() or DEFAULT_OUT_DIR,
            "scale_sch": [c.currentIndex() for c in self._scale_combos],
        }

    def build_cli_args(self, cfg: dict) -> list[str]:
        cmd = [
            sys.executable,
            GEN_SCRIPT,
            "--fft-point", str(cfg["fft_point"]),
            "--data-width", str(cfg["data_width"]),
            "--tw-width", str(cfg["tw_width"]),
            "--round-mode", cfg["round_mode"],
            "--out-dir", cfg["out_dir"],
        ]
        if not cfg["enable_bit_rev"]:
            cmd.append("--no-bit-rev")
        return cmd

    def _on_fft_point_changed(self):
        preset_idx = self.cmb_scale_preset.currentIndex()
        preset_map = {0: 1, 1: 2, 2: 0}
        self._rebuild_scale_combos(preset_val=preset_map.get(preset_idx, 1))
        self._refresh_all()

    def _on_data_width_changed(self):
        dw = self.spn_data_w.value()
        self.spn_frac.setMaximum(max(0, dw - 1))
        if self.spn_frac.value() >= dw:
            self.spn_frac.setValue(max(0, dw - 4))
        self._refresh_all()

    def _on_scale_preset_changed(self, idx: int):
        if self._updating_scale_ui or idx == 3:
            return
        val = {0: 1, 1: 2, 2: 0}[idx]
        self._updating_scale_ui = True
        for cmb in self._scale_combos:
            cmb.setCurrentIndex(val)
        self._updating_scale_ui = False
        self._refresh_all()

    def _on_custom_scale_changed(self):
        if self._updating_scale_ui:
            return
        vals = {c.currentIndex() for c in self._scale_combos}
        self._updating_scale_ui = True
        if vals == {1}:
            self.cmb_scale_preset.setCurrentIndex(0)
        elif vals == {2}:
            self.cmb_scale_preset.setCurrentIndex(1)
        elif vals == {0}:
            self.cmb_scale_preset.setCurrentIndex(2)
        else:
            self.cmb_scale_preset.setCurrentIndex(3)
        self._updating_scale_ui = False
        self._refresh_all()

    def _rebuild_scale_combos(self, preset_val: int = 1):
        # Clear previous grid items immediately so no ghost widgets remain
        while self.scale_grid.count():
            item = self.scale_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._scale_combos.clear()

        n = int(self.cmb_fft_point.currentData() or 16384)
        num_stages = int(math.log2(n)) // 2
        self._updating_scale_ui = True
        for s in range(num_stages):
            row = (s // 4) * 2
            col = s % 4
            lbl = QLabel(f"Stage {s}")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("font-size: 11px; color: #475569; font-weight: bold;")
            cmb = QComboBox()
            cmb.addItems(["00 (÷1)", "01 (÷2)", "10 (÷4)", "11 (÷8)"])
            cmb.setCurrentIndex(preset_val)
            cmb.currentIndexChanged.connect(self._on_custom_scale_changed)
            self.scale_grid.addWidget(lbl, row, col)
            self.scale_grid.addWidget(cmb, row + 1, col)
            self._scale_combos.append(cmb)
        self._updating_scale_ui = False

    def _copy_scale_literal(self):
        QApplication.clipboard().setText(self.lbl_scale_hex.text())

    def _browse_out_dir(self):
        chosen = QFileDialog.getExistingDirectory(self, "Select RTL Output Directory", self.edt_out_dir.text())
        if chosen:
            self.edt_out_dir.setText(chosen)

    # -------------------------------------------------------------------------
    # Live UI Refresh
    # -------------------------------------------------------------------------
    def _refresh_all(self):
        cfg = self.get_config()
        m = compute_ip_metrics(cfg)

        # 1) Update IP Symbol canvas
        self.symbol_widget.update_data(cfg, m)

        # 2) Update Precision labels
        dw, fl, tw = cfg["data_width"], cfg["frac_len"], cfg["tw_width"]
        int_bits = dw - fl
        max_f = ((1 << (dw - 1)) - 1) / float(1 << fl)
        min_f = -(1 << (dw - 1)) / float(1 << fl)
        self.lbl_data_fmt.setText(f"Q{int_bits}.{fl}  range [{min_f:.4g}, +{max_f:.4g}]")
        self.lbl_tw_fmt.setText(f"Q2.{tw-2}  (±1.0 = ±{1 << (tw-2)}, ~{6.02*(tw-2)+1.76:.1f} dB)")

        # 3) Update Scaling Schedule hex literal
        sch = cfg["scale_sch"]
        scale_val = 0
        for s, v in enumerate(sch):
            scale_val |= (v & 0x3) << (2 * s)
        sch_bits = 2 * m["num_stages"]
        hex_digits = (sch_bits + 3) // 4
        bin_parts = "_".join(f"{v:02b}" for v in reversed(sch))
        tot_div = 1 << sum(sch)
        self.lbl_scale_hex.setText(
            f"cfg_scale = {sch_bits}'h{scale_val:0{hex_digits}X}  "
            f"({sch_bits}'b{bin_parts}, total ÷{tot_div:,})"
        )

        # 4) Update Architecture summary box
        serial_est = int(3.01 * m["fft_point"]) if m["fft_point"] >= 4096 else int(2.5 * m["fft_point"])
        savings = max(0.0, (1.0 - m["lat_total"] / serial_est) * 100.0)
        self.lbl_arch_summary.setText(
            f"<b>Architecture:</b> 4-Way Parallel Radix-4 DIF Pipelined Streaming (Overlapped Ping-Pong)<br>"
            f"<b>Compute Stages:</b> {m['num_stages']} radix-4 stages"
            f"{' + 1 digit-reversal stage' if cfg['enable_bit_rev'] else ' (digit-reversal bypassed)'}<br>"
            f"<b>Throughput:</b> 4 complex samples/clk = <b>{m['throughput_msps']:.2f} MSPS</b> "
            f"@ {cfg['clk_mhz']:.2f} MHz (100% continuous back-to-back)<br>"
            f"<b>End-to-End Latency:</b> <b>{m['lat_total']:,} cycles</b> ({m['lat_us']:.2f} µs) "
            f"— ~{savings:.1f}% lower than conventional serial pipelined FFT IP"
        )

        # 5) Populate Implementation Details table
        detail_rows = [
            ("FFT_POINT", f"{m['fft_point']:,}  (4^{m['num_stages']})"),
            ("Compute Stages", f"{m['num_stages']}  (Stage 0 .. {m['num_stages']-1})"),
            ("Output Order", "Natural (Bit-Rev On)" if cfg["enable_bit_rev"] else "Digit-Reversed (Bypass)"),
            ("Latency (Cycles)", f"{m['lat_total']:,} cyc  (no-rev: {m['lat_no_rev']:,})"),
            ("Latency (Time)", f"{m['lat_us']:.3f} µs @ {cfg['clk_mhz']:.2f} MHz"),
            ("Frame Cycles", f"{m['bank_depth']:,} cyc  ({m['frame_us']:.3f} µs)"),
            ("Throughput", f"{m['throughput_msps']:.2f} MSPS  (4 samples/clk)"),
            ("Stage RD_SIGN", str(m["rd_signs"])),
            ("Bit-Rev RD_SIGN", str(m["rev_rd_sign"]) if cfg["enable_bit_rev"] else "Bypassed"),
            ("I/O Bus Width", f"{m['flat_width']} bits  (4 × {m['bus_width']}b)"),
            ("SUM_WIDTH", f"{m['sum_width']} bits  (DATA_WIDTH + 2)"),
            ("PROD_WIDTH", f"{m['prod_width']} bits  (SUM + TW + 1)"),
            ("Twiddle Format", f"Q2.{m['tw_frac']}  (TW={tw}b, exact ±1.0)"),
            ("Rounding Mode", cfg["round_mode"]),
        ]
        self.details_table.setRowCount(len(detail_rows))
        for r, (k, v) in enumerate(detail_rows):
            item_k = QTableWidgetItem(k)
            item_k.setFont(QFont("Sans Serif", 9, QFont.Bold))
            item_v = QTableWidgetItem(v)
            item_v.setFont(QFont("Monospace", 9))
            self.details_table.setItem(r, 0, item_k)
            self.details_table.setItem(r, 1, item_v)

        # 6) Populate Resource Estimates table
        res_rows = [
            (
                f"Commutator RAM ({m['num_stages']}×4)",
                f"{m['comm_bram18']/2:.1f}", f"{m['comm_bram18']}", "0",
                f"~{m['num_stages']*(4*m['bus_width']*2+120):,} / ~{m['num_stages']*(4*m['bus_width']*4+8*m['cnt_width']+64):,}",
            ),
            (
                f"Twiddle ROM ({m['num_stages']-1}×3)",
                f"{m['tw_bram18']/2:.1f}", f"{m['tw_bram18']}", "0",
                f"~{(m['num_stages']-1)*3*(2*tw+40):,} / ~{(m['num_stages']-1)*3*(4*tw+16):,}",
            ),
            (
                f"R4 Butterfly ({m['num_stages']} stg)",
                "0.0", "0", f"{m['dsp48']}",
                f"~{m['num_stages']*(8*m['sum_width']+8*(dw+18)+160):,} / ~{m['num_stages']*(8*m['sum_width']+6*m['prod_width']+4*m['bus_width']+6*tw+32):,}",
            ),
            (
                "Bit-Reverse" if cfg["enable_bit_rev"] else "Bit-Reverse (Off)",
                f"{m['rev_bram18']/2:.1f}", f"{m['rev_bram18']}", "0",
                f"~{4*m['bus_width']*2+120:,} / ~{4*m['bus_width']*4+8*m['cnt_width']+64:,}" if cfg["enable_bit_rev"] else "0 / 0",
            ),
            (
                "TOTAL (Est.)",
                f"{m['total_bram36']:.1f}", f"{m['total_bram18']}", f"{m['dsp48']}",
                f"~{m['luts']:,} / ~{m['ffs']:,}",
            ),
        ]
        self.res_table.setRowCount(len(res_rows))
        for r, row_vals in enumerate(res_rows):
            is_total = r == len(res_rows) - 1
            for c, val in enumerate(row_vals):
                it = QTableWidgetItem(val)
                if c > 0:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if is_total:
                    it.setFont(QFont("Sans Serif", 9, QFont.Bold))
                    it.setBackground(QColor("#EFF6FF"))
                    it.setForeground(QColor("#1E3A5F"))
                self.res_table.setItem(r, c, it)

        # 7) Populate Ports table
        self.ports_table.setRowCount(len(m["ports"]))
        for r, (pname, pdir, pw, pdesc) in enumerate(m["ports"]):
            it_n = QTableWidgetItem(pname)
            it_n.setFont(QFont("Monospace", 9, QFont.Bold))
            it_d = QTableWidgetItem(pdir)
            it_d.setTextAlignment(Qt.AlignCenter)
            it_d.setForeground(QColor("#0284C7") if pdir == "input" else QColor("#0F766E"))
            it_w = QTableWidgetItem(f"{pw}" if pw == 1 else f"[{pw-1}:0] ({pw}b)")
            it_w.setFont(QFont("Monospace", 9))
            it_desc = QTableWidgetItem(pdesc)
            self.ports_table.setItem(r, 0, it_n)
            self.ports_table.setItem(r, 1, it_d)
            self.ports_table.setItem(r, 2, it_w)
            self.ports_table.setItem(r, 3, it_desc)

        # 8) Update CLI preview
        cmd_list = self.build_cli_args(cfg)
        self.edt_cmd_preview.setText(" ".join(cmd_list))
        self.edt_cmd_preview.setCursorPosition(0)

    # -------------------------------------------------------------------------
    # IP Generation Action
    # -------------------------------------------------------------------------
    def generate_ip(self, show_dialog: bool = True) -> bool:
        cfg = self.get_config()
        cmd = self.build_cli_args(cfg)
        self.right_tabs.setCurrentIndex(2)
        self.txt_log.clear()
        self.txt_log.appendPlainText("$ " + " ".join(cmd) + "\n")
        QApplication.processEvents()

        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.txt_log.appendPlainText(p.stdout)
        if p.returncode != 0:
            self.txt_log.appendPlainText(f"\n[ERROR] Generation failed with exit code {p.returncode}")
            if show_dialog:
                QMessageBox.critical(self, "Generation Failed", f"RTL generator exited with code {p.returncode}.")
            return False

        # Optional Verilator lint check
        if self.chk_lint.isChecked() and shutil.which("verilator"):
            sv_files = [
                os.path.join(cfg["out_dir"], fn)
                for fn in (
                    "ultra_fft_tw_rom.sv",
                    "ultra_fft_btf.sv",
                    "ultra_fft_commutator.sv",
                    "ultra_fft_stage.sv",
                    "ultra_fft_bit_rev.sv",
                    "ultra_fft_top.sv",
                )
            ]
            lint_cmd = ["verilator", "--lint-only", "-Wall", "--top-module", "ultra_fft_top"] + sv_files
            self.txt_log.appendPlainText("\n$ " + " ".join(lint_cmd) + "\n")
            QApplication.processEvents()
            lp = subprocess.run(lint_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.txt_log.appendPlainText(lp.stdout)
            if lp.returncode != 0:
                self.txt_log.appendPlainText(f"\n[WARNING] Verilator lint returned {lp.returncode}")
                if show_dialog:
                    QMessageBox.warning(self, "Lint Warning", "RTL generated, but Verilator lint reported issues.")
                return False
            self.txt_log.appendPlainText("[OK] Verilator -Wall lint passed with 0 errors and 0 warnings!")

        if show_dialog:
            QMessageBox.information(
                self,
                "IP Generated",
                f"UltraFFT RTL successfully generated to:\n{cfg['out_dir']}\n\n"
                f"FFT_POINT={cfg['fft_point']}  DATA_WIDTH={cfg['data_width']}  "
                f"TW_WIDTH={cfg['tw_width']}  ROUND={cfg['round_mode']}",
            )
        return True

    def _on_generate_clicked(self):
        self.generate_ip(show_dialog=True)


def run_self_test() -> int:
    """Headless self-test validating GUI construction, live updates, painting, and RTL generation."""
    app = QApplication(sys.argv)
    win = UltraFFTConfigurator()
    win.show()
    app.processEvents()

    # Check default 16384-pt metrics
    m_def = compute_ip_metrics(win.get_config())
    assert m_def["lat_total"] == 11273, f"Expected 11273, got {m_def['lat_total']}"
    assert m_def["dsp48"] == 72, f"Expected 72 DSPs, got {m_def['dsp48']}"

    # Switch to 256-pt, 12-bit data, 14-bit twiddle, HALF_UP, no bit-rev
    win.cmb_fft_point.setCurrentIndex(win.cmb_fft_point.findData(256))
    win.spn_data_w.setValue(12)
    win.spn_tw_w.setValue(14)
    win.rad_half.setChecked(True)
    win.rad_bitrev.setChecked(True)
    tmp_dir = "/tmp/ultra_fft_gui_selftest"
    win.edt_out_dir.setText(tmp_dir)
    app.processEvents()

    m_256 = compute_ip_metrics(win.get_config())
    assert m_256["lat_total"] == 158, f"Expected 158, got {m_256['lat_total']}"
    assert m_256["rev_bram18"] == 0

    # Render IP Symbol to pixmap to verify QPainter code path has zero runtime errors
    pix = win.symbol_widget.grab()
    assert not pix.isNull() and pix.width() > 0

    # Trigger actual RTL generation + Verilator lint
    ok = win.generate_ip(show_dialog=False)
    assert ok, "GUI RTL generation + lint failed!"
    shutil.rmtree(tmp_dir, ignore_errors=True)

    print("[SELF-TEST PASS] UltraFFT GUI constructed, painted, updated, generated RTL, and lint-checked cleanly.")
    win.close()
    return 0


def main():
    if "--self-test" in sys.argv:
        sys.exit(run_self_test())

    app = QApplication(sys.argv)
    app.setApplicationName("UltraFFT IP Configurator")
    win = UltraFFTConfigurator()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
