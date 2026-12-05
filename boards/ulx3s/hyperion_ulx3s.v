// ═════════════════════════════════════════════════════
// HYPERION on a ULX3S 85F (Radiona): the open-tools board
// Chip: Lattice ECP5 LFE5U-85F · 25 MHz crystal
//
// Not the main board any more (that's the Arty A7-100T,
// which you can get on Amazon), but every tool for this
// one is open, so GitHub places and routes Hyperion on it
// on every push: proof the design fits a real chip.
//
//   USB ── FTDI FT231X ── M1 → ftdi_txd (in)
//                      ── L4 ← ftdi_rxd (out)
//   25 MHz crystal ── G2 → clk (Hyperion runs at 25 MHz)
//   PWR button (btn[0], 0 while pressed): reset
//   FIRE1 button (btn[1]): user
//   LEDs 0-5: alive · receiving · computing · sending ·
//   error · a byte was lost; 7: a button is held
//
// A 16×16 tile: 6.4 billion multiply-adds a second. 9
// rows use the ECP5's 156 multiplier blocks, 7 rows build
// theirs from logic. The wire runs at 1,000,000 baud
// (host/hyperion_board.py tries that speed by itself).
//
// Build it: python3 tools/board.py
// Load it:  openFPGALoader -b ulx3s hyperion_ulx3s.bit
// Pins:     boards/ulx3s/ulx3s_v20.lpf
// ═════════════════════════════════════════════════════

module hyperion_ulx3s (
    input        clk_25mhz,
    input  [6:0] btn,          // btn[0] is the PWR button: 0 while pressed. The others: 1 while pressed.
    input        ftdi_txd,     // from the computer
    output       ftdi_rxd,     // to the computer
    output [7:0] led,          // 1 = on
    output       wifi_gpio0    // keep the ESP32 out of the way (1 = the FPGA stays in charge)
);
    wire [5:0] l;
    hyperion_board #(.N(16), .DSP_ROWS(9), .CLK_HZ(25_000_000), .BAUD(1_000_000), .KMAX(256)) board (
        .clk(clk_25mhz), .btn_reset(~btn[0]), .btn_user(btn[1]),
        .uart_rx(ftdi_txd), .uart_tx(ftdi_rxd), .led(l));

    assign led = {|btn[6:1] | ~btn[0], 1'b0, l};
    assign wifi_gpio0 = 1'b1;
endmodule
