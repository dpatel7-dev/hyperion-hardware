// ═════════════════════════════════════════════════════
// HYPERION BOARD: the Hyperion TPU on a real board
//
// Everything a real board needs around the chip:
//
//   USB chip ──wire──▶ UART RX ──▶ FIFO (2 KB) ─▶ Hyperion TPU
//   USB chip ◀─wire─── UART TX ◀───────────────── (N×N tile)
//
//   • reset: for a moment after power-up, and while the
//     reset button is held (the button "bounces", so it
//     has to be steady for 10 ms before it counts)
//   • the FIFO lets the computer send the next command
//     while Hyperion is still busy
//   • link errors: garbled bytes, noise, and bytes lost
//     because the FIFO was full, all counted, so the
//     computer can see them (the TPU's STATS command)
//   • six LEDs:
//       0 alive (a slow blink)   1 receiving
//       2 computing              3 sending
//       4 something went wrong   5 a byte was lost
//     the computer can take them over (LEDS command),
//     and while the user button is held they show how
//     many multiplies it has done (the low 6 bits)
//
// The TPU itself (verilog/hyperion_tpu.v and
// verilog/hyperion_tile.v) is in the hyperion repo.
// ═════════════════════════════════════════════════════

module hyperion_board #(
    parameter N          = 16,           // the tile: N×N multiply-adds every clock (16×16 on the big boards)
    parameter DSP_ROWS   = N,            // tile rows that use the chip's multiplier blocks (the rest use logic)
    parameter CLK_HZ     = 100_000_000,
    parameter BAUD       = 2_000_000,    // two million bits a second over the USB cable
    parameter KMAX       = 256,          // the longest K a matrix can have
    parameter FIFO       = 2048,         // bytes that can wait for the TPU
    parameter TIMEOUT_MS = 200,          // a command that stops halfway is given up after this long
    parameter DEBOUNCE   = CLK_HZ / 100, // clocks a button must be steady (10 ms)
    parameter STRETCH    = CLK_HZ / 10   // clocks an activity LED stays on (0.1 s), so you can see it
) (
    input        clk,
    input        btn_reset,              // 1 while pressed
    input        btn_user,               // 1 while pressed
    input        uart_rx,
    output       uart_tx,
    output [5:0] led                     // 1 = on
);
    localparam CLKS_PER_BIT = (CLK_HZ + BAUD / 2) / BAUD;
    localparam CLK_MHZ      = (CLK_HZ + 500_000) / 1_000_000;
    localparam TIMEOUT      = (CLK_HZ / 1000) * TIMEOUT_MS;

    // ── reset ──
    reg [7:0] boot = 8'd0;                       // counts up after power-up
    wire booting = ~boot[7];
    always @(posedge clk)
        if (booting) boot <= boot + 1'b1;

    wire reset_held, user_held;
    hb_button #(.STEADY(DEBOUNCE)) b_reset (.clk(clk), .raw(btn_reset), .held(reset_held));
    hb_button #(.STEADY(DEBOUNCE)) b_user  (.clk(clk), .raw(btn_user),  .held(user_held));

    reg reset = 1'b1;                            // one flip-flop, so every part sees it on the same clock
    always @(posedge clk) reset <= booting | reset_held;

    // ── the wire in ──
    wire [7:0] rx_byte;
    wire       rx_valid, rx_frame_error, rx_noise;
    hb_uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) urx (
        .clk(clk), .reset(reset), .rx(uart_rx),
        .data(rx_byte), .valid(rx_valid), .frame_error(rx_frame_error), .noise(rx_noise));

    wire [7:0] q_byte;
    wire       q_valid, q_ready, q_full, q_overflow;
    wire [$clog2(FIFO):0] q_peak;
    hb_fifo #(.DEPTH(FIFO)) fifo (
        .clk(clk), .reset(reset), .in_data(rx_byte), .in_valid(rx_valid), .full(q_full), .overflow(q_overflow),
        .out_data(q_byte), .out_valid(q_valid), .out_ready(q_ready), .peak(q_peak));

    // ── the wire out ──
    wire [7:0] tx_byte;
    wire       tx_valid, tx_ready;
    hb_uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) utx (
        .clk(clk), .reset(reset), .data(tx_byte), .valid(tx_valid), .ready(tx_ready), .tx(uart_tx));

    // ── what went wrong on the wire ──
    reg [15:0] link_errors = 0, frame_errors = 0, noise_count = 0, lost = 0;
    always @(posedge clk) begin
        if (reset) begin
            link_errors <= 0; frame_errors <= 0; noise_count <= 0; lost <= 0;
        end else begin
            if (rx_frame_error) frame_errors <= frame_errors + 1'b1;
            if (rx_noise)       noise_count  <= noise_count + 1'b1;
            if (q_overflow)     lost         <= lost + 1'b1;
            if (rx_frame_error | q_overflow) link_errors <= link_errors + 1'b1;
        end
    end

    // ── Hyperion ──
    wire        receiving, computing, sending;
    wire [15:0] errors;
    wire [7:0]  host_leds;
    hyperion_tpu #(.N(N), .DSP_ROWS(DSP_ROWS), .KMAX(KMAX), .CLK_MHZ(CLK_MHZ), .TIMEOUT(TIMEOUT)) tpu (
        .clk(clk), .reset(reset),
        .in_byte(q_byte), .in_valid(q_valid), .in_ready(q_ready),
        .out_byte(tx_byte), .out_valid(tx_valid), .out_ready(tx_ready),
        .receiving(receiving), .computing(computing), .sending(sending),
        .errors(errors), .leds(host_leds), .link_errors(link_errors));

    // ── the lights ──
    reg [25:0] beat = 0;
    always @(posedge clk) beat <= beat + 1'b1;
    wire alive = (beat[25:23] == 3'd0);          // on for 1/8 of the time, every 2^26 clocks (0.67 s at 100 MHz)

    reg        was_computing = 0;
    reg [5:0]  matmuls = 0;
    reg [15:0] errors_seen = 0;
    reg        trouble = 0, lost_one = 0;
    always @(posedge clk) begin
        was_computing <= computing;
        errors_seen <= errors;
        trouble  <= (errors != errors_seen) | rx_frame_error;
        lost_one <= q_overflow;
        if (reset) matmuls <= 0;
        else if (computing & ~was_computing) matmuls <= matmuls + 1'b1;
    end

    wire [5:0] act;
    hb_stretch #(.CLOCKS(STRETCH))     s1 (.clk(clk), .pulse(receiving | q_valid), .on(act[1]));
    hb_stretch #(.CLOCKS(STRETCH))     s2 (.clk(clk), .pulse(computing),           .on(act[2]));
    hb_stretch #(.CLOCKS(STRETCH))     s3 (.clk(clk), .pulse(sending),             .on(act[3]));
    hb_stretch #(.CLOCKS(STRETCH * 5)) s4 (.clk(clk), .pulse(trouble),             .on(act[4]));
    hb_stretch #(.CLOCKS(STRETCH * 5)) s5 (.clk(clk), .pulse(lost_one),            .on(act[5]));
    assign act[0] = alive;

    assign led = user_held    ? matmuls :        // the user button: how many multiplies
                 host_leds[7] ? host_leds[5:0] : // the computer took the lights over
                 act;
endmodule


// A button, made steady: "held" only changes after the button has stayed the same for STEADY clocks.
module hb_button #(
    parameter STEADY = 270_000
) (
    input      clk,
    input      raw,
    output reg held = 1'b0
);
    localparam CW = $clog2(STEADY + 1);
    reg [1:0]    sync = 2'b00;
    reg [CW-1:0] count = 0;
    always @(posedge clk) begin
        sync <= {sync[0], raw};
        if (sync[1] == held)
            count <= 0;
        else if (count == STEADY - 1) begin
            held <= sync[1];
            count <= 0;
        end else
            count <= count + 1'b1;
    end
endmodule


// Keeps an LED on for CLOCKS clocks after each pulse, so a flash that lasts a microsecond can be seen.
module hb_stretch #(
    parameter CLOCKS = 2_700_000
) (
    input  clk,
    input  pulse,
    output on
);
    localparam CW = $clog2(CLOCKS + 1);
    reg [CW-1:0] left = 0;
    always @(posedge clk)
        if (pulse) left <= CLOCKS;
        else if (left != 0) left <= left - 1'b1;
    assign on = (left != 0);
endmodule
