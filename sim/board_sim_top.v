// The Tang Nano 20K top, with the slow real-world times (10 ms debounce, 0.1 s lights)
// made short, so a simulation can get through them.
module hyperion_tangnano20k_sim #(
    parameter BAUD = 115_200, KMAX = 256, TIMEOUT_MS = 2, DEBOUNCE = 2700, STRETCH = 27000
) (
    input clk, input key_reset, input key_user, input uart_rx, output uart_tx, output [5:0] led_n
);
    wire [5:0] led;
    hyperion_board #(.CLK_HZ(27_000_000), .BAUD(BAUD), .KMAX(KMAX), .TIMEOUT_MS(TIMEOUT_MS),
                     .DEBOUNCE(DEBOUNCE), .STRETCH(STRETCH)) board (
        .clk(clk), .btn_reset(key_reset), .btn_user(key_user),
        .uart_rx(uart_rx), .uart_tx(uart_tx), .led(led));
    assign led_n = ~led;
endmodule
