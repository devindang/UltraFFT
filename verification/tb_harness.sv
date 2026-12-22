`timescale 1ns/1ps
// ====================================================================
// [UltraFFT] Parameterized Cocotb Top-Level Testbench Harness
// Supports overriding FFT_POINT, DATA_WIDTH, TW_WIDTH, ENABLE_BIT_REV
// via simulator -G / -g parameter flags for multi-config regression.
// ====================================================================

module tb_harness #(
    parameter int FFT_POINT      = 16384,
    parameter int DATA_WIDTH     = 16,
    parameter int TW_WIDTH       = 16,
    parameter bit ENABLE_BIT_REV = 1'b1
)(
    input  logic                                clk,
    input  logic                                rst,
    input  logic [DATA_WIDTH*2*4-1:0]           din,
    input  logic                                din_vld,
    input  logic                                din_start,
    input  logic [$clog2(FFT_POINT)-1:0]        cfg_scale,
    output logic [DATA_WIDTH*2*4-1:0]           dout,
    output logic                                dout_vld,
    output logic                                dout_start,
    output logic [$clog2(FFT_POINT)/2-1:0]      sts_ovflo_stg,
    output logic                                sts_ovflo
);

    ultra_fft_top #(
        .FFT_POINT     (FFT_POINT),
        .DATA_WIDTH    (DATA_WIDTH),
        .TW_WIDTH      (TW_WIDTH),
        .ENABLE_BIT_REV(ENABLE_BIT_REV)
    ) u_dut (
        .clk           (clk),
        .rst           (rst),
        .din           (din),
        .din_vld       (din_vld),
        .din_start     (din_start),
        .cfg_scale     (cfg_scale),
        .dout          (dout),
        .dout_vld      (dout_vld),
        .dout_start    (dout_start),
        .sts_ovflo_stg (sts_ovflo_stg),
        .sts_ovflo     (sts_ovflo)
    );

    // Unpacked lane-0 debug signals for Analog waveform viewing (Questa / Surfer)
    /* verilator lint_off UNUSEDSIGNAL */
    logic signed [DATA_WIDTH-1:0] dbg_din0_re,  dbg_din0_im;
    logic signed [DATA_WIDTH-1:0] dbg_dout0_re, dbg_dout0_im;
    logic        [DATA_WIDTH:0]   dbg_dout0_mag;
    /* verilator lint_on UNUSEDSIGNAL */

    assign dbg_din0_re  = $signed(din[DATA_WIDTH-1:0]);
    assign dbg_din0_im  = $signed(din[2*DATA_WIDTH-1:DATA_WIDTH]);
    assign dbg_dout0_re = $signed(dout[DATA_WIDTH-1:0]);
    assign dbg_dout0_im = $signed(dout[2*DATA_WIDTH-1:DATA_WIDTH]);

    always_comb begin
        real re_f, im_f;
        re_f = real'(dbg_dout0_re);
        im_f = real'(dbg_dout0_im);
        dbg_dout0_mag = (DATA_WIDTH + 1)'(int'($sqrt(re_f * re_f + im_f * im_f)));
    end

`ifdef VERILATOR
    initial begin
        if ($test$plusargs("TRACE")) begin
            $dumpfile("sim_build/wave.fst");
            $dumpvars(0, tb_harness);
        end
    end
`endif

endmodule
