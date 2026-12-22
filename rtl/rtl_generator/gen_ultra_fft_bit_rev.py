import math


def _compute_bit_rev_rd_sign(fft_point: int) -> int:
    """Compute exact minimum write-counter threshold before bit-rev reads can start.

    Mirrors the safety check in the reference MATLAB fft_rev.m: guarantees that
    for every bank and every cycle, every memory entry is written strictly before
    it is read (with +1 cycle margin so even the last required sample is committed).
    """
    n_cycles = fft_point // 4
    cnt_width = int(math.log2(n_cycles))
    num_pairs = cnt_width // 2

    def reorder_sign(c: int) -> int:
        acc = 0
        for p in range(num_pairs):
            acc += (c >> (2 * p)) & 0x3
        return acc & 0x3

    # For each bank m and address a, record the write cycle t_wr when (m, a) is written.
    # At write cycle t_wr, all 4 lanes write to address = t_wr across the 4 banks.
    # Therefore bank m at address a is ALWAYS written at cycle t_wr = a.
    # At read cycle t_rd (offset by rd_start), bank m reads address rd_bank_addr[m, t_rd].
    # We need t_wr <= t_rd + rd_start  ==>  rd_start >= max_{m, t_rd}(rd_bank_addr[m, t_rd] - t_rd).
    max_diff = 0
    for t_rd in range(n_cycles):
        # Reverse the lower (cnt_width - 2) bits in 2-bit digit pairs
        rev_lower = 0
        for p in range(num_pairs - 1):
            pair = (t_rd >> (2 * p)) & 0x3
            rev_lower = (rev_lower << 2) | pair

        # Logical read addresses for lanes 0..3
        # Highest address among lanes 0..3 at t_rd is always lane 3: (3 << (cnt_width - 2)) | rev_lower
        max_addr = (3 << (cnt_width - 2)) | rev_lower
        diff = max_addr - t_rd
        if diff > max_diff:
            max_diff = diff

    # Cap at n_cycles - 1 (last cycle of frame)
    return min(max_diff, n_cycles - 1)


def generate_bit_rev_module(fft_point: int = 16384, data_width: int = 16) -> str:
    """Generate parameterized 4-way parallel radix-4 digit-reversal module.

    Reorders digit-reversed output from the final FFT stage into natural order
    using a conflict-free 4-bank ping-pong RAM architecture (100% continuous
    back-to-back streaming throughput).
    """
    if fft_point < 16 or (fft_point & (fft_point - 1)) != 0 or int(math.log2(fft_point)) % 2 != 0:
        raise ValueError(f"fft_point must be a power of 4 >= 16, got {fft_point}")

    ram_depth = fft_point // 4
    cnt_width = int(math.log2(ram_depth))
    num_pairs = cnt_width // 2
    rd_sign = _compute_bit_rev_rd_sign(fft_point)

    # Build reversed lower digit-pair concatenation expression for read address
    if num_pairs == 1:
        rd_addr_expr = "2'(i)"
    else:
        pair_slices = [f"st1_cnt[{2*p+1}:{2*p}]" for p in range(num_pairs - 1)]
        rd_addr_expr = "{2'(i), " + ", ".join(pair_slices) + "}"

    sv_code = f"""// ====================================================================
// [UltraFFT] 4-Way Parallel Radix-4 Digit-Reversal (Bit-Reverse)
// Generated config: FFT_POINT={fft_point}  DATA_WIDTH={data_width}
// RAM_DEPTH={ram_depth} (ping-pong x2 = {ram_depth*2})  RD_SIGN={rd_sign}
// ====================================================================

module ultra_fft_bit_rev #(
    parameter int FFT_POINT  = {fft_point},
    parameter int DATA_WIDTH = {data_width}
)(
    input  logic                           clk,
    input  logic                           rst,

    input  logic [DATA_WIDTH*2*4-1:0]      din_flat,
    input  logic                           din_vld,
    input  logic                           din_start,

    output logic [DATA_WIDTH*2*4-1:0]      dout_flat,
    output logic                           dout_vld,
    output logic                           dout_start
);

    localparam int CNT_WIDTH = $clog2(FFT_POINT / 4);
    localparam int CNT_MAX   = (FFT_POINT / 4) - 1;
    localparam int BUS_WIDTH = DATA_WIDTH * 2;
    localparam int RAM_DEPTH = FFT_POINT / 4;
    localparam int NUM_PAIRS = CNT_WIDTH / 2;
    localparam logic [CNT_WIDTH-1:0] RD_SIGN = CNT_WIDTH'({rd_sign});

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
    // Write side (W1 -> W2 -> RAM write)
    // =================================================================
    logic [CNT_WIDTH-1:0] st0_cnt;
    logic [CNT_WIDTH-1:0] wr_idx;
    logic                 wr_buf;

    assign wr_idx = din_start ? '0 : st0_cnt;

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
                    wr_addr_tmp[i] <= wr_idx;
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
    // Read side (R1 -> R2 -> R3 RAM read -> R4 barrel-shift output)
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

    // R1: digit-reversed read address generation + reorder sign
    logic [CNT_WIDTH-1:0] rd_addr_tmp [0:3];
    logic [1:0]           reorder_sign_rd;
    logic                 rd_buf_d1;
    logic                 rd_vld_d1;
    logic                 rd_start_d1;

    always_ff @(posedge clk) begin
        if (rst) begin
            reorder_sign_rd <= 2'b00;
            rd_buf_d1       <= 1'b0;
            rd_vld_d1       <= 1'b0;
            rd_start_d1     <= 1'b0;
            for (int i = 0; i < 4; i++) begin
                rd_addr_tmp[i] <= '0;
            end
        end else begin
            reorder_sign_rd <= calc_reorder_sign(st1_cnt);
            rd_buf_d1       <= rd_buf;
            rd_vld_d1       <= rd_en;
            rd_start_d1     <= rd_en && (st1_cnt == '0);
            for (int i = 0; i < 4; i++) begin
                rd_addr_tmp[i] <= {rd_addr_expr};
            end
        end
    end

    // R2: barrel-shift read addresses to banks
    logic [CNT_WIDTH:0] rd_addr [0:3];
    logic [1:0]         reorder_sign_rd_d1;
    logic               rd_vld_d2;
    logic               rd_start_d2;

    always_ff @(posedge clk) begin
        if (rst) begin
            reorder_sign_rd_d1 <= 2'b00;
            rd_vld_d2          <= 1'b0;
            rd_start_d2        <= 1'b0;
            for (int i = 0; i < 4; i++) begin
                rd_addr[i] <= '0;
            end
        end else begin
            reorder_sign_rd_d1 <= reorder_sign_rd;
            rd_vld_d2          <= rd_vld_d1;
            rd_start_d2        <= rd_start_d1;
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
        end else begin
            reorder_sign_rd_d2 <= reorder_sign_rd_d1;
            rd_vld_d3          <= rd_vld_d2;
            rd_start_d3        <= rd_start_d2;
        end
    end

    // R4: de-shuffle read data to natural lane order
    logic [BUS_WIDTH-1:0] out_lane [0:3];

    always_ff @(posedge clk) begin
        if (rst) begin
            dout_vld   <= 1'b0;
            dout_start <= 1'b0;
            for (int i = 0; i < 4; i++) begin
                out_lane[i] <= '0;
            end
        end else begin
            dout_vld   <= rd_vld_d3;
            dout_start <= rd_start_d3;
            if (rd_vld_d3) begin
                for (int i = 0; i < 4; i++) begin
                    logic [1:0] src_idx;
                    src_idx     = 2'(i) + reorder_sign_rd_d2;
                    out_lane[i] <= rd_data_r[src_idx];
                end
            end else begin
                for (int i = 0; i < 4; i++) begin
                    out_lane[i] <= '0;
                end
            end
        end
    end

    assign dout_flat = {{out_lane[3], out_lane[2], out_lane[1], out_lane[0]}};

endmodule
"""
    return sv_code


if __name__ == "__main__":
    print(generate_bit_rev_module(fft_point=16384, data_width=16))
