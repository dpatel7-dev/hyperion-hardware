// ═════════════════════════════════════════════════════
// HYPERION on a Sipeed Tang Nano 20K
// Chip: Gowin GW2AR-LV18QN88C8/I7 · 27 MHz crystal
//
// The same Hyperion FPGA core as the Arty A7 build
// (verilog/hyperion_fpga_top.v), wired to this board:
//
//   USB-C ── BL616 (USB to UART) ── pin 70 → uart_rx
//                                ── pin 69 ← uart_tx
//   27 MHz crystal ─ pin 4 → clk
//   S1 button (pin 88): reset    S2 button (pin 87): user
//   6 LEDs (pins 15-20): 0 turns one on
//
// LEDs, from the USB end: 0 ready · 1 thinking ·
// 2 sending · 3 byte received · 4 heartbeat · 5 off
//
// Build it: tools/board.py (GitHub does it on every push)
// Pins:     fpga/tangnano20k/tangnano20k.cst
// ═════════════════════════════════════════════════════

module hyperion_tangnano20k (
    input        clk,        // 27 MHz
    input        key_reset,  // S1: 1 while pressed
    input        key_user,   // S2: 1 while pressed
    input        uart_rx,    // from the computer
    output       uart_tx,    // to the computer
    output [5:0] led_n       // 0 = LED on
);

    // ── reset for the first few clocks after power-up, and while S1 is held ──
    reg [4:0] boot = 5'd0;
    wire booting = ~boot[4];
    always @(posedge clk)
        if (booting) boot <= boot + 1'b1;

    // ── Hyperion ──
    wire [3:0] led;
    hyperion_fpga_top #(.CLK_FREQ(27_000_000)) core (
        .CLK100MHZ(clk),                 // 27 MHz here (the port keeps its Arty name)
        .ck_rst(~(key_reset | booting)), // the core wants 0 = reset
        .uart_txd_in(uart_rx),
        .uart_rxd_out(uart_tx),
        .led(led),
        .sw({3'b000, key_user})
    );

    // ── a heartbeat, so you can see it's alive (about 1 blink a second) ──
    reg [24:0] beat = 25'd0;
    always @(posedge clk) beat <= beat + 1'b1;

    assign led_n = ~{1'b0, beat[24], led};

endmodule
