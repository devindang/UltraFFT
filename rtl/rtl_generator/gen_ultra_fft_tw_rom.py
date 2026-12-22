import math


def generate_twiddle_rom_module(fft_point: int = 16384, tw_width: int = 16) -> str:
    """Generate quarter-wave symmetry twiddle factor ROM (BRAM-friendly, 2-cycle latency).

    Twiddle fixed-point format: Q2.(TW_WIDTH-2) (e.g., fix16_14 for TW_WIDTH=16),
    matching the original MATLAB tw_coe.m and VHDL btf_r4.vhd so +/-1.0 are
    represented exactly without gain error or negation overflow.

    Latency: 2 clock cycles
      Cycle 1: synchronous ROM read + quadrant register
      Cycle 2: registered quadrant sign/swap reconstruction
    """
    if fft_point < 16 or (fft_point & (fft_point - 1)) != 0 or int(math.log2(fft_point)) % 2 != 0:
        raise ValueError(f"fft_point must be a power of 4 >= 16, got {fft_point}")
    if tw_width < 4:
        raise ValueError(f"tw_width must be >= 4, got {tw_width}")

    tw_frac = tw_width - 2
    scale = 1 << tw_frac  # Q2.(TW_WIDTH-2): e.g., 16384 for 16-bit
    rom_depth = fft_point // 4
    bus_width = 2 * tw_width
    word_hex_digits = (bus_width + 3) // 4
    mask_tw = (1 << tw_width) - 1

    init_lines = []
    for addr_idx in range(rom_depth):
        theta = (2.0 * math.pi * addr_idx) / fft_point
        cos_fixed = int(round(math.cos(theta) * scale))
        sin_fixed = int(round(math.sin(theta) * scale))

        # Pack {sin, cos} into a single 2*TW_WIDTH word
        packed = ((sin_fixed & mask_tw) << tw_width) | (cos_fixed & mask_tw)
        init_lines.append(f"        rom[{addr_idx}] = {bus_width}'h{packed:0{word_hex_digits}X};")

    rom_init_block = "\n".join(init_lines)

    sv_code = f"""// ====================================================================
// [UltraFFT] Quarter-Wave Symmetry Twiddle Factor ROM
// Generated for: FFT_POINT={fft_point}  TW_WIDTH={tw_width} (Q2.{tw_frac})
// ROM_DEPTH={rom_depth}  |  Latency: 2 cycles (BRAM-friendly)
// ====================================================================

module ultra_fft_tw_rom #(
    parameter int FFT_POINT = {fft_point},
    parameter int TW_WIDTH  = {tw_width}
)(
    input  logic                         clk,
    input  logic                         rst,
    input  logic [$clog2(FFT_POINT)-1:0] full_addr,
    input  logic                         in_valid,
    output logic [TW_WIDTH*2-1:0]        dout_flat,
    output logic                         out_valid
);

    localparam int ADDR_WIDTH     = $clog2(FFT_POINT);
    localparam int ROM_ADDR_WIDTH = ADDR_WIDTH - 2;
    localparam int ROM_DEPTH      = FFT_POINT / 4;
    localparam int TW_BUS_W       = TW_WIDTH * 2;

    // Quarter-wave ROM storing {{sin(theta), cos(theta)}} in Q2.(TW_WIDTH-2)
    (* rom_style = "block" *) logic [TW_BUS_W-1:0] rom [0:ROM_DEPTH-1];

    initial begin
{rom_init_block}
    end

    // Stage 1: Synchronous ROM read + register quadrant & valid
    logic [TW_BUS_W-1:0] rom_dout;
    logic [1:0]          quad_r;
    logic                vld_r;

    always_ff @(posedge clk) begin
        rom_dout <= rom[full_addr[ROM_ADDR_WIDTH-1:0]];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            quad_r <= 2'b00;
            vld_r  <= 1'b0;
        end else begin
            quad_r <= full_addr[ADDR_WIDTH-1:ROM_ADDR_WIDTH];
            vld_r  <= in_valid;
        end
    end

    // Stage 2: Registered quadrant reconstruction for W_N^k = exp(-j*2*pi*k/N)
    //   Q0 (00): +cos - j*sin
    //   Q1 (01): -sin - j*cos
    //   Q2 (10): -cos + j*sin
    //   Q3 (11): +sin + j*cos
    logic signed [TW_WIDTH-1:0] cos_val, sin_val;
    logic signed [TW_WIDTH-1:0] final_re, final_im;

    assign cos_val = $signed(rom_dout[TW_WIDTH-1:0]);
    assign sin_val = $signed(rom_dout[TW_BUS_W-1:TW_WIDTH]);

    always_ff @(posedge clk) begin
        if (rst) begin
            final_re  <= '0;
            final_im  <= '0;
            out_valid <= 1'b0;
        end else begin
            out_valid <= vld_r;
            case (quad_r)
                2'b00: begin final_re <=  cos_val; final_im <= -sin_val; end
                2'b01: begin final_re <= -sin_val; final_im <= -cos_val; end
                2'b10: begin final_re <= -cos_val; final_im <=  sin_val; end
                2'b11: begin final_re <=  sin_val; final_im <=  cos_val; end
                default: begin final_re <= '0; final_im <= '0; end
            endcase
        end
    end

    assign dout_flat = {{final_im, final_re}};

endmodule
"""
    return sv_code


if __name__ == "__main__":
    code = generate_twiddle_rom_module(fft_point=64, tw_width=16)
    print(code)
