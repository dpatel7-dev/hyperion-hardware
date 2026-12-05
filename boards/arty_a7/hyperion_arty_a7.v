// ═════════════════════════════════════════════════════
// HYPERION on a Digilent Arty A7-35T
// Chip: Xilinx Artix-7 XC7A35T · 100 MHz clock
//
// The same board as the Tang Nano 20K build
// (rtl/hyperion_board.v), with this board's pins:
//   USB (FTDI) ── uart_txd_in → Hyperion → uart_rxd_out
//   RESET button: reset · BTN0: user
//   LD4-LD7: alive, receiving, computing, sending
//   LD0 red: error · LD1 red: a byte was lost
//
// Build it with Xilinx Vivado (free WebPACK edition, on a
// Windows or Linux PC): the files are listed in docs/BOARDS.md
// ═════════════════════════════════════════════════════

module hyperion_arty_a7 (
    input        CLK100MHZ,
    input        ck_rst,        // the RESET button: 0 while pressed
    input  [3:0] btn,           // BTN0-BTN3: 1 while pressed
    input        uart_txd_in,   // from the computer
    output       uart_rxd_out,  // to the computer
    output [3:0] led,           // LD4-LD7
    output       led0_r,
    output       led1_r
);
    wire [5:0] l;
    hyperion_board #(.CLK_HZ(100_000_000), .BAUD(115_200), .KMAX(256)) board (
        .clk(CLK100MHZ), .btn_reset(~ck_rst), .btn_user(btn[0]),
        .uart_rx(uart_txd_in), .uart_tx(uart_rxd_out), .led(l));
    assign led    = l[3:0];
    assign led0_r = l[4];
    assign led1_r = l[5];
endmodule
