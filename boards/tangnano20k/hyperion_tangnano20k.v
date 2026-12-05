// ═════════════════════════════════════════════════════
// HYPERION on a Sipeed Tang Nano 20K
// Chip: Gowin GW2AR-LV18QN88C8/I7 · 27 MHz crystal
//
//   USB-C ── BL616 (USB to serial) ── pin 70 → uart_rx
//                                  ── pin 69 ← uart_tx
//   27 MHz crystal ── pin 4 → clk
//   S1 button (pin 88): reset    S2 button (pin 87): user
//   6 LEDs (pins 15-20): 0 turns one on
//
// The board (rtl/hyperion_board.v) runs the Hyperion TPU
// from the hyperion repo: an 8×8 systolic tile, 64
// multiply-adds every clock, 1.7 billion a second.
//
// LEDs, from the USB end: 0 alive · 1 receiving ·
// 2 computing · 3 sending · 4 error · 5 a byte was lost
// Hold S2: they show how many multiplies it has done.
//
// Build it: python3 tools/board.py (GitHub does it on
// every push, and keeps the bitstream)
// Pins:     boards/tangnano20k/tangnano20k.cst
// ═════════════════════════════════════════════════════

module hyperion_tangnano20k #(
    parameter BAUD = 115_200
) (
    input        clk,        // 27 MHz
    input        key_reset,  // S1: 1 while pressed
    input        key_user,   // S2: 1 while pressed
    input        uart_rx,    // from the computer
    output       uart_tx,    // to the computer
    output [5:0] led_n       // 0 = LED on
);
    wire [5:0] led;
    hyperion_board #(.CLK_HZ(27_000_000), .BAUD(BAUD), .KMAX(256)) board (
        .clk(clk), .btn_reset(key_reset), .btn_user(key_user),
        .uart_rx(uart_rx), .uart_tx(uart_tx), .led(led));
    assign led_n = ~led;
endmodule
