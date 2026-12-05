// ═════════════════════════════════════════════════════
// HYPERION on a ULX3S 85F (Radiona)
// Chip: Lattice ECP5 LFE5U-85F · 25 MHz crystal
//
//   USB ── FTDI FT231X (USB to serial) ── M1 → ftdi_txd (in)
//                                      ── L4 ← ftdi_rxd (out)
//   25 MHz crystal ── G2 → PLL → 50 MHz for Hyperion
//   PWR button (btn[0], 0 while pressed): reset
//   FIRE1 button (btn[1]): user
//   8 LEDs: 0 alive · 1 receiving · 2 computing · 3 sending
//           4 error · 5 a byte was lost · 6 the PLL is
//           locked · 7 on while a button is held
//
// A 16×16 systolic tile: 256 multiply-adds every clock,
// 12.8 billion a second at 50 MHz. The ECP5 has 156
// multiplier blocks, so the first 9 rows (144 cells)
// use them and the other 7 rows build theirs from logic.
// The wire runs at 1,000,000 baud.
//
// Build it: python3 tools/board.py (GitHub does it on
// every push, and keeps the bitstream)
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
    // ── 25 MHz → 50 MHz: VCO = 25 × 2 × 12 = 600 MHz, and 600 / 12 = 50 ──
    wire clk, locked;
    (* FREQUENCY_PIN_CLKI = "25" *)
    (* FREQUENCY_PIN_CLKOP = "50" *)
    (* ICP_CURRENT = "12" *) (* LPF_RESISTOR = "8" *) (* MFG_ENABLE_FILTEROPAMP = "1" *) (* MFG_GMCREF_SEL = "2" *)
    EHXPLLL #(
        .PLLRST_ENA("DISABLED"), .INTFB_WAKE("DISABLED"), .STDBY_ENABLE("DISABLED"),
        .DPHASE_SOURCE("DISABLED"),
        .OUTDIVIDER_MUXA("DIVA"), .OUTDIVIDER_MUXB("DIVB"), .OUTDIVIDER_MUXC("DIVC"), .OUTDIVIDER_MUXD("DIVD"),
        .CLKI_DIV(1),
        .CLKOP_ENABLE("ENABLED"), .CLKOP_DIV(12), .CLKOP_CPHASE(5), .CLKOP_FPHASE(0),
        .FEEDBK_PATH("CLKOP"), .CLKFB_DIV(2)
    ) pll (
        .RST(1'b0), .STDBY(1'b0), .CLKI(clk_25mhz), .CLKOP(clk), .CLKFB(clk), .CLKINTFB(),
        .PHASESEL0(1'b0), .PHASESEL1(1'b0), .PHASEDIR(1'b1), .PHASESTEP(1'b1), .PHASELOADREG(1'b1),
        .PLLWAKESYNC(1'b0), .ENCLKOP(1'b0), .LOCK(locked)
    );

    wire [5:0] l;
    hyperion_board #(.N(16), .DSP_ROWS(9), .CLK_HZ(50_000_000), .BAUD(1_000_000), .KMAX(256)) board (
        .clk(clk), .btn_reset(~btn[0] | ~locked), .btn_user(btn[1]),
        .uart_rx(ftdi_txd), .uart_tx(ftdi_rxd), .led(l));

    assign led = {|btn[6:1] | ~btn[0], locked, l};
    assign wifi_gpio0 = 1'b1;
endmodule
