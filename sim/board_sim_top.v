// The Arty A7-100T's Hyperion (rtl/hyperion_board.v) for the virtual board: the simulation makes the
// 100 MHz clock, and the slow real-world times (10 ms debounce, 0.1 s lights) made short, so a
// simulation can get through them.
module hyperion_board_sim #(
    parameter N = 16, DSP_ROWS = 14, CLK_HZ = 100_000_000, BAUD = 2_000_000, KMAX = 256,
    parameter TIMEOUT_MS = 2, DEBOUNCE = CLK_HZ / 10_000, STRETCH = CLK_HZ / 1_000
) (
    input clk, input btn_reset, input btn_user, input uart_rx, output uart_tx, output [5:0] led
);
    hyperion_board #(.N(N), .DSP_ROWS(DSP_ROWS), .CLK_HZ(CLK_HZ), .BAUD(BAUD), .KMAX(KMAX),
                     .TIMEOUT_MS(TIMEOUT_MS), .DEBOUNCE(DEBOUNCE), .STRETCH(STRETCH)) board (
        .clk(clk), .btn_reset(btn_reset), .btn_user(btn_user),
        .uart_rx(uart_rx), .uart_tx(uart_tx), .led(led));
endmodule
