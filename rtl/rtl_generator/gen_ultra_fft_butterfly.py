def generate_flat_butterfly_r4(
    data_width: int = 16,
    tw_width: int = 16,
    round_mode: str = "CONVERGENT",
) -> str:
    """Generate parameterized radix-4 DIF butterfly core (3-cycle synchronous pipeline).

    Pipeline (all 4 lanes, o_vld, o_start, o_ovflo are 100% cycle-aligned):
      Stage 1 (reg): Radix-4 add/sub matrix + twiddle & control register
      Stage 2 (reg): Complex multiply (PROD_WIDTH = SUM_WIDTH + TW_WIDTH + 1)
                     + 1-cycle delay for add1 & control
      Stage 3 (reg): Round + saturate (registered outputs for high Fmax)

    Twiddle format: Q2.(TW_WIDTH-2), so post-multiply shift = (TW_WIDTH - 2) + scale.
    """
    if round_mode == "TRUNCATE":
        rnd_decls = ""
        rnd_logic = """            din_shifted = din >>> shift;"""
    elif round_mode == "HALF_UP":
        rnd_decls = """        logic signed [63:0]             half, din_rnd;"""
        rnd_logic = """            half    = 64'sd0;
            din_rnd = din;
            if (shift == 0) begin
                din_shifted = din;
            end else begin
                half        = 64'sd1 <<< (shift - 1);
                din_rnd     = din + half;
                din_shifted = din_rnd >>> shift;
            end"""
    elif round_mode == "CONVERGENT":
        rnd_decls = """        logic signed [63:0]             half, tie_mask, din_rnd;
        logic                           tie_detect;"""
        rnd_logic = """            half       = 64'sd0;
            tie_mask   = 64'sd0;
            din_rnd    = din;
            tie_detect = 1'b0;
            if (shift == 0) begin
                din_shifted = din;
            end else begin
                half       = 64'sd1 <<< (shift - 1);
                tie_mask   = (64'sd1 <<< shift) - 64'sd1;
                din_rnd    = din + half;
                tie_detect = ((din & tie_mask) == half);
                if (tie_detect) begin
                    din_rnd[shift] = 1'b0;
                end
                din_shifted = din_rnd >>> shift;
            end"""
    else:
        raise ValueError(f"Unsupported Rounding Mode: {round_mode}")

    btf_sv = f"""// ====================================================================
// [UltraFFT] Parameterized Radix-4 DIF Butterfly Core
// Default config: DATA_WIDTH={data_width}  TW_WIDTH={tw_width}  ROUND={round_mode}
// Twiddle format: Q2.(TW_WIDTH-2)  |  Pipeline latency: 3 cycles
// ====================================================================

module ultra_fft_btf #(
    parameter int DATA_WIDTH = {data_width},
    parameter int TW_WIDTH   = {tw_width}
)(
    input  logic                        clk,
    input  logic                        rst,
    input  logic                        i_vld,
    input  logic                        i_start,

    input  logic [DATA_WIDTH*2-1:0]     iv_din1,
    input  logic [DATA_WIDTH*2-1:0]     iv_din2,
    input  logic [DATA_WIDTH*2-1:0]     iv_din3,
    input  logic [DATA_WIDTH*2-1:0]     iv_din4,

    input  logic [TW_WIDTH*2-1:0]       iv_tw2,
    input  logic [TW_WIDTH*2-1:0]       iv_tw3,
    input  logic [TW_WIDTH*2-1:0]       iv_tw4,

    input  logic [1:0]                  iv_scale,

    output logic [DATA_WIDTH*2-1:0]     ov_dout1,
    output logic [DATA_WIDTH*2-1:0]     ov_dout2,
    output logic [DATA_WIDTH*2-1:0]     ov_dout3,
    output logic [DATA_WIDTH*2-1:0]     ov_dout4,
    output logic                        o_vld,
    output logic                        o_start,
    output logic                        o_ovflo
);

    localparam int BUS_WIDTH  = DATA_WIDTH * 2;
    localparam int TW_BUS_W   = TW_WIDTH * 2;
    localparam int TW_FRAC    = TW_WIDTH - 2;
    localparam int SUM_WIDTH  = DATA_WIDTH + 2;
    localparam int PROD_WIDTH = SUM_WIDTH + TW_WIDTH + 1;

    // Unpack signed real/imag inputs
    logic signed [DATA_WIDTH-1:0] d1_r, d1_i, d2_r, d2_i, d3_r, d3_i, d4_r, d4_i;
    assign d1_r = $signed(iv_din1[DATA_WIDTH-1:0]);
    assign d1_i = $signed(iv_din1[BUS_WIDTH-1:DATA_WIDTH]);
    assign d2_r = $signed(iv_din2[DATA_WIDTH-1:0]);
    assign d2_i = $signed(iv_din2[BUS_WIDTH-1:DATA_WIDTH]);
    assign d3_r = $signed(iv_din3[DATA_WIDTH-1:0]);
    assign d3_i = $signed(iv_din3[BUS_WIDTH-1:DATA_WIDTH]);
    assign d4_r = $signed(iv_din4[DATA_WIDTH-1:0]);
    assign d4_i = $signed(iv_din4[BUS_WIDTH-1:DATA_WIDTH]);

    // =================================================================
    // Stage 1: Radix-4 Add/Sub Matrix (registered)
    // =================================================================
    logic signed [SUM_WIDTH-1:0] add1_r, add1_i;
    logic signed [SUM_WIDTH-1:0] add2_r, add2_i;
    logic signed [SUM_WIDTH-1:0] add3_r, add3_i;
    logic signed [SUM_WIDTH-1:0] add4_r, add4_i;
    logic [TW_BUS_W-1:0]         tw2_r1, tw3_r1, tw4_r1;
    logic                        vld_d1, start_d1;
    logic [1:0]                  scale_d1;

    always_ff @(posedge clk) begin
        if (rst) begin
            add1_r   <= '0; add1_i <= '0;
            add2_r   <= '0; add2_i <= '0;
            add3_r   <= '0; add3_i <= '0;
            add4_r   <= '0; add4_i <= '0;
            tw2_r1   <= '0; tw3_r1 <= '0; tw4_r1 <= '0;
            vld_d1   <= 1'b0;
            start_d1 <= 1'b0;
            scale_d1 <= 2'b00;
        end else begin
            // btf1 = d1 + d2 + d3 + d4
            add1_r <= SUM_WIDTH'(d1_r) + SUM_WIDTH'(d2_r) + SUM_WIDTH'(d3_r) + SUM_WIDTH'(d4_r);
            add1_i <= SUM_WIDTH'(d1_i) + SUM_WIDTH'(d2_i) + SUM_WIDTH'(d3_i) + SUM_WIDTH'(d4_i);

            // btf2 = (d1 - j*d2 - d3 + j*d4)
            add2_r <= SUM_WIDTH'(d1_r) + SUM_WIDTH'(d2_i) - SUM_WIDTH'(d3_r) - SUM_WIDTH'(d4_i);
            add2_i <= SUM_WIDTH'(d1_i) - SUM_WIDTH'(d2_r) - SUM_WIDTH'(d3_i) + SUM_WIDTH'(d4_r);

            // btf3 = (d1 - d2 + d3 - d4)
            add3_r <= SUM_WIDTH'(d1_r) - SUM_WIDTH'(d2_r) + SUM_WIDTH'(d3_r) - SUM_WIDTH'(d4_r);
            add3_i <= SUM_WIDTH'(d1_i) - SUM_WIDTH'(d2_i) + SUM_WIDTH'(d3_i) - SUM_WIDTH'(d4_i);

            // btf4 = (d1 + j*d2 - d3 - j*d4)
            add4_r <= SUM_WIDTH'(d1_r) - SUM_WIDTH'(d2_i) - SUM_WIDTH'(d3_r) + SUM_WIDTH'(d4_i);
            add4_i <= SUM_WIDTH'(d1_i) + SUM_WIDTH'(d2_r) - SUM_WIDTH'(d3_i) - SUM_WIDTH'(d4_r);

            tw2_r1   <= iv_tw2;
            tw3_r1   <= iv_tw3;
            tw4_r1   <= iv_tw4;
            vld_d1   <= i_vld;
            start_d1 <= i_start;
            scale_d1 <= iv_scale;
        end
    end

    // =================================================================
    // Stage 2: Complex Multiply by Twiddle Factors (registered)
    //          + 1-cycle alignment delay for add1 & control
    // =================================================================
    logic signed [TW_WIDTH-1:0]   tw2_r, tw2_i, tw3_r, tw3_i, tw4_r, tw4_i;
    logic signed [PROD_WIDTH-1:0] mul2_re, mul2_im;
    logic signed [PROD_WIDTH-1:0] mul3_re, mul3_im;
    logic signed [PROD_WIDTH-1:0] mul4_re, mul4_im;
    logic signed [SUM_WIDTH-1:0]  add1_r_d1, add1_i_d1;
    logic                         vld_d2, start_d2;
    logic [1:0]                   scale_d2;

    assign tw2_r = $signed(tw2_r1[TW_WIDTH-1:0]);
    assign tw2_i = $signed(tw2_r1[TW_BUS_W-1:TW_WIDTH]);
    assign tw3_r = $signed(tw3_r1[TW_WIDTH-1:0]);
    assign tw3_i = $signed(tw3_r1[TW_BUS_W-1:TW_WIDTH]);
    assign tw4_r = $signed(tw4_r1[TW_WIDTH-1:0]);
    assign tw4_i = $signed(tw4_r1[TW_BUS_W-1:TW_WIDTH]);

    always_ff @(posedge clk) begin
        if (rst) begin
            mul2_re   <= '0; mul2_im   <= '0;
            mul3_re   <= '0; mul3_im   <= '0;
            mul4_re   <= '0; mul4_im   <= '0;
            add1_r_d1 <= '0; add1_i_d1 <= '0;
            vld_d2    <= 1'b0;
            start_d2  <= 1'b0;
            scale_d2  <= 2'b00;
        end else begin
            mul2_re <= (PROD_WIDTH'(add2_r) * PROD_WIDTH'(tw2_r))
                     - (PROD_WIDTH'(add2_i) * PROD_WIDTH'(tw2_i));
            mul2_im <= (PROD_WIDTH'(add2_r) * PROD_WIDTH'(tw2_i))
                     + (PROD_WIDTH'(add2_i) * PROD_WIDTH'(tw2_r));

            mul3_re <= (PROD_WIDTH'(add3_r) * PROD_WIDTH'(tw3_r))
                     - (PROD_WIDTH'(add3_i) * PROD_WIDTH'(tw3_i));
            mul3_im <= (PROD_WIDTH'(add3_r) * PROD_WIDTH'(tw3_i))
                     + (PROD_WIDTH'(add3_i) * PROD_WIDTH'(tw3_r));

            mul4_re <= (PROD_WIDTH'(add4_r) * PROD_WIDTH'(tw4_r))
                     - (PROD_WIDTH'(add4_i) * PROD_WIDTH'(tw4_i));
            mul4_im <= (PROD_WIDTH'(add4_r) * PROD_WIDTH'(tw4_i))
                     + (PROD_WIDTH'(add4_i) * PROD_WIDTH'(tw4_r));

            add1_r_d1 <= add1_r;
            add1_i_d1 <= add1_i;
            vld_d2    <= vld_d1;
            start_d2  <= start_d1;
            scale_d2  <= scale_d1;
        end
    end

    // =================================================================
    // Stage 3: Round + Saturate (combinational -> registered output)
    //   add1     uses shift = scale
    //   mul2/3/4 uses shift = TW_FRAC + scale
    // =================================================================
    function automatic logic [DATA_WIDTH:0] round_and_sat(
        input logic signed [63:0] din,
        input int                 shift
    );
        localparam logic signed [63:0] MAX_POS =  (64'sd1 <<< (DATA_WIDTH - 1)) - 64'sd1;
        localparam logic signed [63:0] MIN_NEG = -(64'sd1 <<< (DATA_WIDTH - 1));

        logic signed [63:0]             din_shifted;
{rnd_decls}
        logic signed [DATA_WIDTH-1:0]   dout;
        logic                           ovflo;
        begin
{rnd_logic}

            if (din_shifted > MAX_POS) begin
                ovflo = 1'b1;
                dout  = MAX_POS[DATA_WIDTH-1:0];
            end else if (din_shifted < MIN_NEG) begin
                ovflo = 1'b1;
                dout  = MIN_NEG[DATA_WIDTH-1:0];
            end else begin
                ovflo = 1'b0;
                dout  = din_shifted[DATA_WIDTH-1:0];
            end

            return {{ovflo, dout}};
        end
    endfunction

    logic [BUS_WIDTH-1:0] dout1_comb, dout2_comb, dout3_comb, dout4_comb;
    logic [7:0]           ovflo_flags;

    always_comb begin
        automatic int shift_add = int'(scale_d2);
        automatic int shift_mul = TW_FRAC + int'(scale_d2);

        {{ovflo_flags[0], dout1_comb[DATA_WIDTH-1:0]}}          = round_and_sat(64'(add1_r_d1), shift_add);
        {{ovflo_flags[1], dout1_comb[BUS_WIDTH-1:DATA_WIDTH]}}  = round_and_sat(64'(add1_i_d1), shift_add);

        {{ovflo_flags[2], dout2_comb[DATA_WIDTH-1:0]}}          = round_and_sat(64'(mul2_re), shift_mul);
        {{ovflo_flags[3], dout2_comb[BUS_WIDTH-1:DATA_WIDTH]}}  = round_and_sat(64'(mul2_im), shift_mul);

        {{ovflo_flags[4], dout3_comb[DATA_WIDTH-1:0]}}          = round_and_sat(64'(mul3_re), shift_mul);
        {{ovflo_flags[5], dout3_comb[BUS_WIDTH-1:DATA_WIDTH]}}  = round_and_sat(64'(mul3_im), shift_mul);

        {{ovflo_flags[6], dout4_comb[DATA_WIDTH-1:0]}}          = round_and_sat(64'(mul4_re), shift_mul);
        {{ovflo_flags[7], dout4_comb[BUS_WIDTH-1:DATA_WIDTH]}}  = round_and_sat(64'(mul4_im), shift_mul);
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            ov_dout1 <= '0;
            ov_dout2 <= '0;
            ov_dout3 <= '0;
            ov_dout4 <= '0;
            o_vld    <= 1'b0;
            o_start  <= 1'b0;
            o_ovflo  <= 1'b0;
        end else begin
            o_vld   <= vld_d2;
            o_start <= start_d2;
            if (vld_d2) begin
                ov_dout1 <= dout1_comb;
                ov_dout2 <= dout2_comb;
                ov_dout3 <= dout3_comb;
                ov_dout4 <= dout4_comb;
                o_ovflo  <= |ovflo_flags;
            end else begin
                ov_dout1 <= '0;
                ov_dout2 <= '0;
                ov_dout3 <= '0;
                ov_dout4 <= '0;
                o_ovflo  <= 1'b0;
            end
        end
    end

endmodule
"""
    return btf_sv


if __name__ == "__main__":
    print(generate_flat_butterfly_r4(data_width=16, tw_width=16, round_mode="CONVERGENT"))
