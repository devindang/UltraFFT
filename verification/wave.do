# UltraFFT Analog Waveform Layout for Questa / ModelSim
# Usage:
#   vsim -view <path/to/wave.wlf> -do wave.do &

onerror {resume}
quietly WaveActivateNextPane {} 0

add wave -noupdate -divider {Control & Status}
add wave -noupdate /tb_harness/clk
add wave -noupdate /tb_harness/rst
add wave -noupdate /tb_harness/din_vld
add wave -noupdate /tb_harness/din_start
add wave -noupdate /tb_harness/dout_vld
add wave -noupdate /tb_harness/dout_start
add wave -noupdate /tb_harness/sts_ovflo
add wave -noupdate -radix binary /tb_harness/sts_ovflo_stg

add wave -noupdate -divider {Time-Domain Input Lane 0 (Analog, Signed)}
add wave -noupdate -format Analog-Step -height 90 -radix decimal /tb_harness/dbg_din0_re
add wave -noupdate -format Analog-Step -height 90 -radix decimal /tb_harness/dbg_din0_im

add wave -noupdate -divider {Freq-Domain Output Magnitude |X[4k]| (Analog, Unsigned)}
add wave -noupdate -color Cyan -format Analog-Step -height 150 -radix unsigned /tb_harness/dbg_dout0_mag

add wave -noupdate -divider {Freq-Domain Output Lane 0 Re/Im (Analog, Signed)}
add wave -noupdate -format Analog-Step -height 90 -radix decimal /tb_harness/dbg_dout0_re
add wave -noupdate -format Analog-Step -height 90 -radix decimal /tb_harness/dbg_dout0_im

TreeUpdate [SetDefaultTree]
configure wave -namecolwidth 230
configure wave -valuecolwidth 90
configure wave -signalnamewidth 1
configure wave -timelineunits us
update
wave zoom full
