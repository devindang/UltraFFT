import math


def generate_top_module(
    fft_point: int = 16384,
    data_width: int = 16,
    tw_width: int = 16,
    enable_bit_rev: bool = True,
) -> str:
    """Generate the top-level UltraFFT module cascading all radix-4 stages and optional bit-rev.

    Architecture:
        din -> Stage 0 -> Stage 1 -> ... -> Stage N-1 -> [Bit-Rev] -> dout
    where N = log4(FFT_POINT).

    Features:
      - Per-stage 2-bit scaling schedule: cfg_scale[2*s +: 2] for stage s
      - Stage-to-stage frame start propagation (din_start -> ... -> dout_start)
      - Optional natural-order output via ENABLE_BIT_REV parameter
      - Both per-stage overflow vector (sts_ovflo_stg) and combined sts_ovflo
    """
    if fft_point < 16 or (fft_point & (fft_point - 1)) != 0 or int(math.log2(fft_point)) % 2 != 0:
        raise ValueError(f"fft_point must be a power of 4 >= 16, got {fft_point}")

    fft_width = int(math.log2(fft_point))
    num_stages = fft_width // 2
    bit_rev_default = 1 if enable_bit_rev else 0

    sv_code = f"""// ====================================================================
// [UltraFFT] Top-Level 4-Way Parallel Radix-4 Pipelined FFT
// Generated config: FFT_POINT={fft_point}  DATA_WIDTH={data_width}  TW_WIDTH={tw_width}
// STAGES={num_stages}  ENABLE_BIT_REV={bit_rev_default}
// ====================================================================

module ultra_fft_top #(
    parameter int FFT_POINT      = {fft_point},
    parameter int DATA_WIDTH     = {data_width},
    parameter int TW_WIDTH       = {tw_width},
    parameter bit ENABLE_BIT_REV = 1'b{bit_rev_default}
)(
    input  logic                                    clk,
    input  logic                                    rst,

    input  logic [DATA_WIDTH*2*4-1:0]               din,
    input  logic                                    din_vld,
    input  logic                                    din_start,
    input  logic [$clog2(FFT_POINT)-1:0]            cfg_scale,   // 2 bits per stage: [2*s +: 2]

    output logic [DATA_WIDTH*2*4-1:0]               dout,
    output logic                                    dout_vld,
    output logic                                    dout_start,
    output logic [$clog2(FFT_POINT)/2-1:0]          sts_ovflo_stg,
    output logic                                    sts_ovflo
);

    localparam int FFT_WIDTH  = $clog2(FFT_POINT);
    localparam int NUM_STAGES = FFT_WIDTH / 2;
    localparam int FLAT_WIDTH = DATA_WIDTH * 2 * 4;

    // Inter-stage interconnect arrays (index 0 = input, index NUM_STAGES = final stage output)
    logic [FLAT_WIDTH-1:0] stg_data  [0:NUM_STAGES];
    logic                  stg_vld   [0:NUM_STAGES];
    logic                  stg_start [0:NUM_STAGES];
    logic [NUM_STAGES-1:0] stg_ovflo;

    // Input register stage (clean timing boundary, matching reference fft_r4.vhd)
    always_ff @(posedge clk) begin
        if (rst) begin
            stg_data[0]  <= '0;
            stg_vld[0]   <= 1'b0;
            stg_start[0] <= 1'b0;
        end else begin
            stg_data[0]  <= din;
            stg_vld[0]   <= din_vld;
            stg_start[0] <= din_start;
        end
    end

    // Cascade NUM_STAGES radix-4 stages
    genvar s;
    generate
        for (s = 0; s < NUM_STAGES; s++) begin : gen_stage
            ultra_fft_stage #(
                .FFT_POINT (FFT_POINT),
                .DATA_WIDTH(DATA_WIDTH),
                .TW_WIDTH  (TW_WIDTH),
                .STAGE     (s)
            ) u_stage (
                .clk        (clk),
                .rst        (rst),
                .din        (stg_data[s]),
                .din_vld    (stg_vld[s]),
                .din_start  (stg_start[s]),
                .cfg_scale  (cfg_scale[2*s +: 2]),
                .dout       (stg_data[s+1]),
                .dout_vld   (stg_vld[s+1]),
                .dout_start (stg_start[s+1]),
                .sts_ovflo  (stg_ovflo[s])
            );
        end
    endgenerate

    // Optional radix-4 digit-reversal stage (natural-order output)
    logic [FLAT_WIDTH-1:0] rev_data;
    logic                  rev_vld;
    logic                  rev_start;

    generate
        if (ENABLE_BIT_REV) begin : gen_bit_rev
            ultra_fft_bit_rev #(
                .FFT_POINT (FFT_POINT),
                .DATA_WIDTH(DATA_WIDTH)
            ) u_bit_rev (
                .clk       (clk),
                .rst       (rst),
                .din_flat  (stg_data[NUM_STAGES]),
                .din_vld   (stg_vld[NUM_STAGES]),
                .din_start (stg_start[NUM_STAGES]),
                .dout_flat (rev_data),
                .dout_vld  (rev_vld),
                .dout_start(rev_start)
            );
        end else begin : gen_no_bit_rev
            assign rev_data  = stg_data[NUM_STAGES];
            assign rev_vld   = stg_vld[NUM_STAGES];
            assign rev_start = stg_start[NUM_STAGES];
        end
    endgenerate

    // Output register stage
    always_ff @(posedge clk) begin
        if (rst) begin
            dout       <= '0;
            dout_vld   <= 1'b0;
            dout_start <= 1'b0;
        end else begin
            dout_vld <= rev_vld;
            if (rev_vld) begin
                dout       <= rev_data;
                dout_start <= rev_start;
            end else begin
                dout       <= '0;
                dout_start <= 1'b0;
            end
        end
    end

    assign sts_ovflo_stg = stg_ovflo;
    assign sts_ovflo     = |stg_ovflo;

endmodule
"""
    return sv_code


if __name__ == "__main__":
    print(generate_top_module(fft_point=16384, data_width=16, tw_width=16, enable_bit_rev=True))
