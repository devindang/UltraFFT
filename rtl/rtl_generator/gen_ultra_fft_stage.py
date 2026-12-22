import math


def gen_fft_stage(fft_point: int = 16384, data_width: int = 16, tw_width: int = 16) -> str:
    """Generate a complete radix-4 pipelined FFT stage module.

    Pipeline alignment inside each stage:
      - u_commutator outputs (comm_rd_data, comm_rd_vld, comm_rd_start, comm_rd_cnt)
        aligned on the same clock cycle T0.
      - For STAGE < NUM_STAGES - 1:
          * Twiddle path: T1 = registered tw2/3/4_addr (1 cycle),
                          T2..T3 = ultra_fft_tw_rom (2 cycles) -> aligned at T3.
          * Data/ctrl path: 3-stage pipeline (pipe_*[0..2]) -> aligned at T3.
      - For STAGE == NUM_STAGES - 1:
          * Twiddle factors are identically 1 + 0j (no ROMs instantiated).
      - u_butterfly (3-cycle pipeline) processes aligned data & twiddles and
        propagates dout, dout_vld, dout_start, sts_ovflo.
    """
    if fft_point < 16 or (fft_point & (fft_point - 1)) != 0 or int(math.log2(fft_point)) % 2 != 0:
        raise ValueError(f"fft_point must be a power of 4 >= 16, got {fft_point}")

    sv_code = f"""// ====================================================================
// [UltraFFT] Parameterized Radix-4 FFT Stage Module
// Default config: FFT_POINT={fft_point}  DATA_WIDTH={data_width}  TW_WIDTH={tw_width}
// ====================================================================

module ultra_fft_stage #(
    parameter int FFT_POINT  = {fft_point},
    parameter int DATA_WIDTH = {data_width},
    parameter int TW_WIDTH   = {tw_width},
    parameter int STAGE      = 0
)(
    input  logic                                clk,
    input  logic                                rst,

    input  logic [DATA_WIDTH*2*4-1:0]           din,
    input  logic                                din_vld,
    input  logic                                din_start,
    input  logic [1:0]                          cfg_scale,

    output logic [DATA_WIDTH*2*4-1:0]           dout,
    output logic                                dout_vld,
    output logic                                dout_start,
    output logic                                sts_ovflo
);

    localparam int FFT_WIDTH  = $clog2(FFT_POINT);
    localparam int NUM_STAGES = FFT_WIDTH / 2;
    localparam int CNT_WIDTH  = $clog2(FFT_POINT / 4);
    localparam int BUS_WIDTH  = DATA_WIDTH * 2;
    localparam int TW_BUS_W   = TW_WIDTH * 2;
    localparam int TW_FRAC    = TW_WIDTH - 2;

    // Constant +1.0 + j*0.0 in Q2.(TW_WIDTH-2)
    localparam logic [TW_WIDTH-1:0] TW_ONE_RE  = TW_WIDTH'(1) << TW_FRAC;
    localparam logic [TW_BUS_W-1:0] TW_UNITY   = {{{{TW_WIDTH{{1'b0}}}}, TW_ONE_RE}};

    // =================================================================
    // Commutator (conflict-free 4-bank ping-pong RAM)
    //   comm_rd_data, comm_rd_vld, comm_rd_start, comm_rd_cnt are all aligned.
    // =================================================================
    logic [BUS_WIDTH*4-1:0] comm_rd_data;
    logic                   comm_rd_vld;
    logic                   comm_rd_start;
    logic [CNT_WIDTH-1:0]   comm_rd_cnt;

    ultra_fft_commutator #(
        .FFT_POINT (FFT_POINT),
        .DATA_WIDTH(DATA_WIDTH),
        .STAGE     (STAGE)
    ) u_commutator (
        .clk           (clk),
        .rst           (rst),
        .din_flat      (din),
        .din_vld       (din_vld),
        .din_start     (din_start),
        .rd_data_flat  (comm_rd_data),
        .rd_vld        (comm_rd_vld),
        .rd_start      (comm_rd_start),
        .rd_cnt        (comm_rd_cnt)
    );

    // =================================================================
    // Twiddle Factor Lookup & 3-Cycle Alignment Pipeline
    //   Last stage (STAGE == NUM_STAGES - 1) has W^0 = 1 and bypasses ROMs.
    // =================================================================
    logic [BUS_WIDTH*4-1:0] btf_in_flat;
    logic                   btf_in_vld;
    logic                   btf_in_start;
    logic [TW_BUS_W-1:0]    tw2_data, tw3_data, tw4_data;

    generate
        if (STAGE == NUM_STAGES - 1) begin : gen_no_tw_rom
            logic _unused_cnt;
            assign _unused_cnt  = &{{1'b0, comm_rd_cnt}};
            assign btf_in_flat  = comm_rd_data;
            assign btf_in_vld   = comm_rd_vld;
            assign btf_in_start = comm_rd_start;
            assign tw2_data     = TW_UNITY;
            assign tw3_data     = TW_UNITY;
            assign tw4_data     = TW_UNITY;
        end else begin : gen_tw_rom
            localparam int TW_MASK_BITS = CNT_WIDTH - 2 * STAGE;
            localparam logic [FFT_WIDTH-1:0] TW_MASK =
                (FFT_WIDTH'(1) << TW_MASK_BITS) - FFT_WIDTH'(1);

            // Combinational base twiddle address from comm_rd_cnt
            logic [FFT_WIDTH-1:0] tw_base_comb;
            assign tw_base_comb = (FFT_WIDTH'(comm_rd_cnt) & TW_MASK) << (2 * STAGE);

            // Cycle T1: register tw2/3/4 addresses together
            logic [FFT_WIDTH-1:0] tw2_addr, tw3_addr, tw4_addr;
            logic                 tw_in_vld;

            always_ff @(posedge clk) begin
                if (rst) begin
                    tw2_addr  <= '0;
                    tw3_addr  <= '0;
                    tw4_addr  <= '0;
                    tw_in_vld <= 1'b0;
                end else begin
                    tw2_addr  <= tw_base_comb;
                    tw3_addr  <= tw_base_comb << 1;
                    tw4_addr  <= (tw_base_comb << 1) + tw_base_comb;
                    tw_in_vld <= comm_rd_vld;
                end
            end

            // Cycles T2..T3: 2-cycle synchronous Twiddle ROMs
            logic tw2_vld_unused, tw3_vld_unused, tw4_vld_unused;

            ultra_fft_tw_rom #(
                .FFT_POINT(FFT_POINT),
                .TW_WIDTH (TW_WIDTH)
            ) u_tw2_rom (
                .clk      (clk),
                .rst      (rst),
                .full_addr(tw2_addr),
                .in_valid (tw_in_vld),
                .dout_flat(tw2_data),
                .out_valid(tw2_vld_unused)
            );

            ultra_fft_tw_rom #(
                .FFT_POINT(FFT_POINT),
                .TW_WIDTH (TW_WIDTH)
            ) u_tw3_rom (
                .clk      (clk),
                .rst      (rst),
                .full_addr(tw3_addr),
                .in_valid (tw_in_vld),
                .dout_flat(tw3_data),
                .out_valid(tw3_vld_unused)
            );

            ultra_fft_tw_rom #(
                .FFT_POINT(FFT_POINT),
                .TW_WIDTH (TW_WIDTH)
            ) u_tw4_rom (
                .clk      (clk),
                .rst      (rst),
                .full_addr(tw4_addr),
                .in_valid (tw_in_vld),
                .dout_flat(tw4_data),
                .out_valid(tw4_vld_unused)
            );

            // Cycles T1..T3: 3-stage data/valid/start alignment pipe
            logic [BUS_WIDTH*4-1:0] pipe_data  [0:2];
            logic                   pipe_vld   [0:2];
            logic                   pipe_start [0:2];

            always_ff @(posedge clk) begin
                if (rst) begin
                    for (int k = 0; k < 3; k++) begin
                        pipe_data[k]  <= '0;
                        pipe_vld[k]   <= 1'b0;
                        pipe_start[k] <= 1'b0;
                    end
                end else begin
                    pipe_data[0]  <= comm_rd_data;
                    pipe_vld[0]   <= comm_rd_vld;
                    pipe_start[0] <= comm_rd_start;

                    pipe_data[1]  <= pipe_data[0];
                    pipe_vld[1]   <= pipe_vld[0];
                    pipe_start[1] <= pipe_start[0];

                    pipe_data[2]  <= pipe_data[1];
                    pipe_vld[2]   <= pipe_vld[1];
                    pipe_start[2] <= pipe_start[1];
                end
            end

            assign btf_in_flat  = pipe_data[2];
            assign btf_in_vld   = pipe_vld[2];
            assign btf_in_start = pipe_start[2];
        end
    endgenerate

    // =================================================================
    // Radix-4 Butterfly (3-cycle synchronous pipeline)
    // =================================================================
    logic [BUS_WIDTH-1:0] btf_din1, btf_din2, btf_din3, btf_din4;
    logic [BUS_WIDTH-1:0] btf_dout1, btf_dout2, btf_dout3, btf_dout4;
    logic                 btf_vld, btf_start, btf_ovflo;

    assign {{btf_din4, btf_din3, btf_din2, btf_din1}} = btf_in_flat;

    ultra_fft_btf #(
        .DATA_WIDTH(DATA_WIDTH),
        .TW_WIDTH  (TW_WIDTH)
    ) u_butterfly (
        .clk      (clk),
        .rst      (rst),
        .i_vld    (btf_in_vld),
        .i_start  (btf_in_start),
        .iv_din1  (btf_din1),
        .iv_din2  (btf_din2),
        .iv_din3  (btf_din3),
        .iv_din4  (btf_din4),
        .iv_tw2   (tw2_data),
        .iv_tw3   (tw3_data),
        .iv_tw4   (tw4_data),
        .iv_scale (cfg_scale),
        .ov_dout1 (btf_dout1),
        .ov_dout2 (btf_dout2),
        .ov_dout3 (btf_dout3),
        .ov_dout4 (btf_dout4),
        .o_vld    (btf_vld),
        .o_start  (btf_start),
        .o_ovflo  (btf_ovflo)
    );

    assign dout       = {{btf_dout4, btf_dout3, btf_dout2, btf_dout1}};
    assign dout_vld   = btf_vld;
    assign dout_start = btf_start;
    assign sts_ovflo  = btf_ovflo;

endmodule
"""
    return sv_code


if __name__ == "__main__":
    print(gen_fft_stage(fft_point=16384, data_width=16, tw_width=16))
