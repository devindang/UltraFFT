import math


def gen_fft_commutator(fft_point: int = 16384, data_width: int = 16) -> str:
    """Generate the conflict-free 4-bank commutator + ping-pong RAM module.

    Supports any FFT_POINT = 4^N (N >= 2) and any DATA_WIDTH.
    Architecture:
      - Write side (W1 -> W2 -> RAM write):
          Exact bit-insertion address mapping (drop LSB 2 bits, insert 2-bit bank),
          Xie & Fu mod-4 barrel-shift bank mapping, ping-pong buffer toggle per frame.
      - Read side (R1 -> R2 -> R3 BRAM sync read -> R4 barrel-shift de-shuffle):
          Exact bit-insertion read address mapping, 4-cycle aligned outputs:
          rd_data_flat, rd_vld, rd_start, rd_cnt are all cycle-aligned.
    """
    if fft_point < 16 or (fft_point & (fft_point - 1)) != 0 or int(math.log2(fft_point)) % 2 != 0:
        raise ValueError(f"fft_point must be a power of 4 >= 16, got {fft_point}")

    ram_depth = fft_point // 4

    sv_code = f"""// ====================================================================
// [UltraFFT] Conflict-Free 4-Bank Commutator + Ping-Pong RAM
// Default config: FFT_POINT={fft_point}  DATA_WIDTH={data_width}  RAM_DEPTH={ram_depth}
//
// Write side: drop cnt[1:0] & insert bank bits + barrel-shift -> 4-bank RAM
// Read side:  drop cnt[1:0] & insert bank bits + barrel-shift <- 4-bank RAM
// Outputs rd_data_flat, rd_vld, rd_start, rd_cnt are all cycle-aligned.
// ====================================================================

module ultra_fft_commutator #(
    parameter int FFT_POINT  = {fft_point},
    parameter int DATA_WIDTH = {data_width},
    parameter int STAGE      = 0
)(
    input  logic                                clk,
    input  logic                                rst,

    input  logic [DATA_WIDTH*2*4-1:0]           din_flat,
    input  logic                                din_vld,
    input  logic                                din_start,

    output logic [DATA_WIDTH*2*4-1:0]           rd_data_flat,
    output logic                                rd_vld,
    output logic                                rd_start,
    output logic [$clog2(FFT_POINT/4)-1:0]      rd_cnt
);

    localparam int FFT_WIDTH  = $clog2(FFT_POINT);
    localparam int NUM_STAGES = FFT_WIDTH / 2;
    localparam int CNT_WIDTH  = $clog2(FFT_POINT / 4);
    localparam int CNT_MAX    = (FFT_POINT / 4) - 1;
    localparam int BUS_WIDTH  = DATA_WIDTH * 2;
    localparam int RAM_DEPTH  = FFT_POINT / 4;
    localparam int NUM_PAIRS  = CNT_WIDTH / 2;

    // Safe read-start threshold: (3 << (CNT_WIDTH - 2*EFF_STAGE)), clamped <= CNT_MAX.
    // Provides 1 extra cycle of write-before-read margin over the theoretical minimum
    // (3072, 3072, 768, 192, 48, 12, 3 for 16384-pt) and supports 100% continuous
    // back-to-back streaming via ping-pong buffering.
    localparam int EFF_STAGE   = (STAGE == 0) ? 1 : STAGE;
    localparam int RD_SIGN_RAW = 3 << (CNT_WIDTH - 2 * EFF_STAGE);
    localparam logic [CNT_WIDTH-1:0] RD_SIGN =
        (RD_SIGN_RAW > CNT_MAX) ? CNT_WIDTH'(CNT_MAX) : CNT_WIDTH'(RD_SIGN_RAW);

    // Helper: sum of 2-bit digit pairs mod 4 (Xie & Fu conflict-free bank sign)
    function automatic logic [1:0] calc_reorder_sign(input logic [CNT_WIDTH-1:0] cnt);
        logic [1:0] acc;
        acc = 2'b00;
        for (int p = 0; p < NUM_PAIRS; p++) begin
            acc = acc + cnt[p*2 +: 2];
        end
        return acc;
    endfunction

    // =================================================================
    // Write-side counter & W1 (address gen + input register alignment)
    // =================================================================
    logic [CNT_WIDTH-1:0] st0_cnt;
    logic [CNT_WIDTH-1:0] wr_idx;
    logic                 wr_buf;

    // wr_idx is ALWAYS 0 on the first cycle of a frame, whether din_start is 1 or 0
    assign wr_idx = din_start ? '0 : st0_cnt;

    // Combinational write address mapping (exact bit insertion into wr_idx[CNT_WIDTH-1:2])
    logic [CNT_WIDTH-1:0] wr_addr_comb [0:3];
    generate
        if (STAGE == 0) begin : gen_wr_st0
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    wr_addr_comb[i] = wr_idx;
                end
            end
        end else if (CNT_WIDTH == 2) begin : gen_wr_min
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    wr_addr_comb[i] = 2'(i);
                end
            end
        end else if (STAGE == 1) begin : gen_wr_st1
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    wr_addr_comb[i] = {{2'(i), wr_idx[CNT_WIDTH-1:2]}};
                end
            end
        end else if (STAGE == NUM_STAGES - 1) begin : gen_wr_last
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    wr_addr_comb[i] = {{wr_idx[CNT_WIDTH-1:2], 2'(i)}};
                end
            end
        end else begin : gen_wr_mid
            localparam int WR_HI_LSB = CNT_WIDTH - 2 * (STAGE - 1);
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    wr_addr_comb[i] = {{wr_idx[CNT_WIDTH-1:WR_HI_LSB], 2'(i), wr_idx[WR_HI_LSB-1:2]}};
                end
            end
        end
    endgenerate

    logic [BUS_WIDTH-1:0] din_lane_d1 [0:3];
    logic [CNT_WIDTH-1:0] wr_addr_tmp [0:3];
    logic [1:0]           reorder_sign_wr;
    logic                 wr_vld_d1;
    logic [CNT_WIDTH-1:0] wr_cnt_d1;
    logic                 wr_buf_d1;

    always_ff @(posedge clk) begin
        if (rst) begin
            st0_cnt         <= '0;
            wr_buf          <= 1'b0;
            wr_vld_d1       <= 1'b0;
            wr_cnt_d1       <= '0;
            wr_buf_d1       <= 1'b0;
            reorder_sign_wr <= 2'b00;
            for (int i = 0; i < 4; i++) begin
                din_lane_d1[i] <= '0;
                wr_addr_tmp[i] <= '0;
            end
        end else begin
            wr_vld_d1 <= din_vld;
            if (din_vld) begin
                if (wr_idx == CNT_WIDTH'(CNT_MAX)) begin
                    st0_cnt <= '0;
                    wr_buf  <= ~wr_buf;
                end else begin
                    st0_cnt <= wr_idx + 1'b1;
                end

                wr_cnt_d1       <= wr_idx;
                wr_buf_d1       <= wr_buf;
                reorder_sign_wr <= calc_reorder_sign(wr_idx);

                for (int i = 0; i < 4; i++) begin
                    din_lane_d1[i] <= din_flat[i*BUS_WIDTH +: BUS_WIDTH];
                    wr_addr_tmp[i] <= wr_addr_comb[i];
                end
            end
        end
    end

    // W2: barrel-shift write data & addresses into conflict-free banks
    logic [BUS_WIDTH-1:0] wr_din  [0:3];
    logic [CNT_WIDTH:0]   wr_addr [0:3];
    logic                 ram_wr_en;

    always_ff @(posedge clk) begin
        if (rst) begin
            ram_wr_en <= 1'b0;
            for (int i = 0; i < 4; i++) begin
                wr_din[i]  <= '0;
                wr_addr[i] <= '0;
            end
        end else begin
            ram_wr_en <= wr_vld_d1;
            for (int i = 0; i < 4; i++) begin
                logic [1:0] src_idx;
                src_idx    = 2'(i) - reorder_sign_wr;
                wr_din[i]  <= din_lane_d1[src_idx];
                wr_addr[i] <= {{wr_buf_d1, wr_addr_tmp[src_idx]}};
            end
        end
    end

    // =================================================================
    // 4-Bank Ping-Pong Simple Dual-Port RAM (BRAM-friendly, no reset)
    // =================================================================
    (* ram_style = "block" *) logic [BUS_WIDTH-1:0] ram_bank0 [0:2*RAM_DEPTH-1];
    (* ram_style = "block" *) logic [BUS_WIDTH-1:0] ram_bank1 [0:2*RAM_DEPTH-1];
    (* ram_style = "block" *) logic [BUS_WIDTH-1:0] ram_bank2 [0:2*RAM_DEPTH-1];
    (* ram_style = "block" *) logic [BUS_WIDTH-1:0] ram_bank3 [0:2*RAM_DEPTH-1];

    always_ff @(posedge clk) begin
        if (ram_wr_en) begin
            ram_bank0[wr_addr[0]] <= wr_din[0];
            ram_bank1[wr_addr[1]] <= wr_din[1];
            ram_bank2[wr_addr[2]] <= wr_din[2];
            ram_bank3[wr_addr[3]] <= wr_din[3];
        end
    end

    // =================================================================
    // Read-side control (supports back-to-back continuous frames)
    // =================================================================
    logic                 rd_start_pulse;
    logic                 rd_en;
    logic [CNT_WIDTH-1:0] st1_cnt;
    logic                 rd_buf;

    assign rd_start_pulse = wr_vld_d1 && (wr_cnt_d1 == RD_SIGN);

    always_ff @(posedge clk) begin
        if (rst) begin
            rd_en   <= 1'b0;
            st1_cnt <= '0;
            rd_buf  <= 1'b0;
        end else if (rd_start_pulse) begin
            rd_en   <= 1'b1;
            st1_cnt <= '0;
            rd_buf  <= wr_buf_d1;
        end else if (rd_en) begin
            if (st1_cnt == CNT_WIDTH'(CNT_MAX)) begin
                rd_en   <= 1'b0;
                st1_cnt <= '0;
            end else begin
                st1_cnt <= st1_cnt + 1'b1;
            end
        end
    end

    // Combinational read address mapping (exact bit insertion into st1_cnt[CNT_WIDTH-1:2])
    logic [CNT_WIDTH-1:0] rd_addr_comb [0:3];
    generate
        if (STAGE == NUM_STAGES - 1) begin : gen_rd_last
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    rd_addr_comb[i] = st1_cnt;
                end
            end
        end else if (CNT_WIDTH == 2) begin : gen_rd_min
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    rd_addr_comb[i] = 2'(i);
                end
            end
        end else if (STAGE == 0) begin : gen_rd_st0
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    rd_addr_comb[i] = {{2'(i), st1_cnt[CNT_WIDTH-1:2]}};
                end
            end
        end else if (STAGE == NUM_STAGES - 2) begin : gen_rd_penult
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    rd_addr_comb[i] = {{st1_cnt[CNT_WIDTH-1:2], 2'(i)}};
                end
            end
        end else begin : gen_rd_mid
            localparam int RD_HI_LSB = CNT_WIDTH - 2 * STAGE;
            always_comb begin
                for (int i = 0; i < 4; i++) begin
                    rd_addr_comb[i] = {{st1_cnt[CNT_WIDTH-1:RD_HI_LSB], 2'(i), st1_cnt[RD_HI_LSB-1:2]}};
                end
            end
        end
    endgenerate

    // R1: register read addresses, reorder sign, valid, start, and counter
    logic [CNT_WIDTH-1:0] rd_addr_tmp [0:3];
    logic [1:0]           reorder_sign_rd;
    logic                 rd_buf_d1;
    logic                 rd_vld_d1;
    logic                 rd_start_d1;
    logic [CNT_WIDTH-1:0] rd_cnt_d1;

    always_ff @(posedge clk) begin
        if (rst) begin
            reorder_sign_rd <= 2'b00;
            rd_buf_d1       <= 1'b0;
            rd_vld_d1       <= 1'b0;
            rd_start_d1     <= 1'b0;
            rd_cnt_d1       <= '0;
            for (int i = 0; i < 4; i++) begin
                rd_addr_tmp[i] <= '0;
            end
        end else begin
            reorder_sign_rd <= calc_reorder_sign(st1_cnt);
            rd_buf_d1       <= rd_buf;
            rd_vld_d1       <= rd_en;
            rd_start_d1     <= rd_en && (st1_cnt == '0);
            rd_cnt_d1       <= st1_cnt;
            for (int i = 0; i < 4; i++) begin
                rd_addr_tmp[i] <= rd_addr_comb[i];
            end
        end
    end

    // R2: barrel-shift read addresses to banks
    logic [CNT_WIDTH:0]   rd_addr [0:3];
    logic [1:0]           reorder_sign_rd_d1;
    logic                 rd_vld_d2;
    logic                 rd_start_d2;
    logic [CNT_WIDTH-1:0] rd_cnt_d2;

    always_ff @(posedge clk) begin
        if (rst) begin
            reorder_sign_rd_d1 <= 2'b00;
            rd_vld_d2          <= 1'b0;
            rd_start_d2        <= 1'b0;
            rd_cnt_d2          <= '0;
            for (int i = 0; i < 4; i++) begin
                rd_addr[i] <= '0;
            end
        end else begin
            reorder_sign_rd_d1 <= reorder_sign_rd;
            rd_vld_d2          <= rd_vld_d1;
            rd_start_d2        <= rd_start_d1;
            rd_cnt_d2          <= rd_cnt_d1;
            for (int i = 0; i < 4; i++) begin
                logic [1:0] src_idx;
                src_idx    = 2'(i) - reorder_sign_rd;
                rd_addr[i] <= {{rd_buf_d1, rd_addr_tmp[src_idx]}};
            end
        end
    end

    // R3: synchronous RAM read (no reset on read data for BRAM inference)
    logic [BUS_WIDTH-1:0] rd_data_r [0:3];
    logic [1:0]           reorder_sign_rd_d2;
    logic                 rd_vld_d3;
    logic                 rd_start_d3;
    logic [CNT_WIDTH-1:0] rd_cnt_d3;

    always_ff @(posedge clk) begin
        rd_data_r[0] <= ram_bank0[rd_addr[0]];
        rd_data_r[1] <= ram_bank1[rd_addr[1]];
        rd_data_r[2] <= ram_bank2[rd_addr[2]];
        rd_data_r[3] <= ram_bank3[rd_addr[3]];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            reorder_sign_rd_d2 <= 2'b00;
            rd_vld_d3          <= 1'b0;
            rd_start_d3        <= 1'b0;
            rd_cnt_d3          <= '0;
        end else begin
            reorder_sign_rd_d2 <= reorder_sign_rd_d1;
            rd_vld_d3          <= rd_vld_d2;
            rd_start_d3        <= rd_start_d2;
            rd_cnt_d3          <= rd_cnt_d2;
        end
    end

    // R4: de-shuffle read data to natural lane order (all outputs aligned here)
    logic [BUS_WIDTH-1:0] btf_din [0:3];

    always_ff @(posedge clk) begin
        if (rst) begin
            rd_vld   <= 1'b0;
            rd_start <= 1'b0;
            rd_cnt   <= '0;
            for (int i = 0; i < 4; i++) begin
                btf_din[i] <= '0;
            end
        end else begin
            rd_vld   <= rd_vld_d3;
            rd_start <= rd_start_d3;
            rd_cnt   <= rd_cnt_d3;
            if (rd_vld_d3) begin
                for (int i = 0; i < 4; i++) begin
                    logic [1:0] src_idx;
                    src_idx    = 2'(i) + reorder_sign_rd_d2;
                    btf_din[i] <= rd_data_r[src_idx];
                end
            end else begin
                for (int i = 0; i < 4; i++) begin
                    btf_din[i] <= '0;
                end
            end
        end
    end

    assign rd_data_flat = {{btf_din[3], btf_din[2], btf_din[1], btf_din[0]}};

endmodule
"""
    return sv_code


if __name__ == "__main__":
    print(gen_fft_commutator(fft_point=16384, data_width=16))
