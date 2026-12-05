`timescale 1ns/1ps
// ═════════════════════════════════════════════════════
// THE VIRTUAL BOARD
//
// Hyperion's board (a ULX3S's, or an Arty's) in simulation, with the real world
// around it, the way tools/hwtest.py sets it up:
//
//   • the 50 MHz clock, a little off if you like
//     (real crystals are, by up to 50 ppm)
//   • the computer's serial port, with its own clock,
//     which can run a few percent fast or slow
//   • the wire: noise spikes on it, gaps between USB
//     packets
//   • the reset and user buttons, which bounce
//   • the 6 LEDs, watched the whole time
//
// It reads a script (+script=FILE), one step a line:
//   1 BYTE 0       the computer sends a byte
//   2 US 0         nothing on the wire for US microseconds
//   3 NS 0         a noise spike: the wire dips for NS nanoseconds
//   4 N US         wait until N answers have come back (give up after US)
//   5 US BOUNCES   press the reset button for US microseconds (it bounces)
//   6 0 0          forget a half-heard answer (after a reset)
//   7 US BOUNCES   hold the user button for US microseconds
//   8 MARK 0       write a marker, so the script's steps can be told apart
//   0 0 0          the end
// and writes what happened (+out=FILE):
//   R time byte    the computer got a byte       F time       ...a garbled one
//   A time n       answer n is complete           T time n     waited for answer n, but it never came
//   L time bits    the LEDs changed               M time mark  a marker
//   X name value   counts from inside the board, at the end
//
// Time is in nanoseconds. -DGATES runs it on the
// synthesized netlist instead (no peeking inside then).
// ═════════════════════════════════════════════════════
module board_tb;
    parameter N          = 16;           // the tile
    parameter DSP_ROWS   = 9;
    parameter CLK_HZ     = 50_000_000;
    parameter BAUD       = 1_000_000;
    parameter KMAX       = 256;
    parameter TIMEOUT_MS = 2;            // short, so a stuck command can be seen in a short simulation
    parameter DEBOUNCE   = CLK_HZ / 10_000;  // 100 µs (the real board waits 10 ms)
    parameter STRETCH    = CLK_HZ / 1_000;   // 1 ms

    // ── the crystal ──
    integer clk_ppm = 0;
    real    half_ns;
    reg     clk = 0;
    initial begin
        if (!$value$plusargs("clk_ppm=%d", clk_ppm)) clk_ppm = 0;
        half_ns = 1.0e9 / (2.0 * CLK_HZ * (1.0 + clk_ppm / 1.0e6));
        forever #(half_ns) clk = ~clk;
    end

    // ── the board ──
    reg        btn_reset = 0, btn_user = 0;
    reg        to_board = 1;             // the wire into the FPGA (idle is 1)
    wire       from_board;
    wire [5:0] led;
`ifdef GATES
    // the netlist yosys made: its settings were fixed when it was made (tools/hwtest.py passes the same ones here)
    hyperion_board_sim dut (
`else
    hyperion_board_sim #(.N(N), .DSP_ROWS(DSP_ROWS), .CLK_HZ(CLK_HZ), .BAUD(BAUD), .KMAX(KMAX), .TIMEOUT_MS(TIMEOUT_MS),
                         .DEBOUNCE(DEBOUNCE), .STRETCH(STRETCH)) dut (
`endif
        .clk(clk), .btn_reset(btn_reset), .btn_user(btn_user),
        .uart_rx(to_board), .uart_tx(from_board), .led(led));

    // ── the computer's serial port ──
    integer host_ppm = 0;                // its clock: + is fast, - is slow (in millionths)
    real    bit_ns, host_bit_ns;
    integer out_fd, script_fd;
    reg [8*256:1] script_name, out_name;

    // the computer listening: it times every bit with its own clock
    reg [7:0] rx_byte;
    integer   b, answers = 0, want = -1, got_n = 0;   // answers: complete answer frames
    integer   frame_state = 0, frame_left = 0;
    always begin
        @(negedge from_board);
        #(host_bit_ns * 1.5);
        for (b = 0; b < 8; b = b + 1) begin rx_byte[b] = from_board; #(host_bit_ns); end
        if (from_board !== 1'b1) begin
            $fdisplay(out_fd, "F %0d", $time);
        end else begin
            $fdisplay(out_fd, "R %0d %h", $time, rx_byte);
            got_n = got_n + 1;
            // count complete answers: 5A status len_lo len_hi payload... check
            case (frame_state)
                0: if (rx_byte == 8'h5A) frame_state = 1;
                1: frame_state = 2;
                2: begin frame_left = rx_byte; frame_state = 3; end
                3: begin frame_left = frame_left + 256 * rx_byte + 1; frame_state = 4; end
                4: begin
                    frame_left = frame_left - 1;
                    if (frame_left == 0) begin
                        frame_state = 0;
                        answers = answers + 1;
                        $fdisplay(out_fd, "A %0d %0d", $time, answers);
                    end
                end
            endcase
        end
        // still in the stop bit: straight back to waiting for the next start bit (a slow
        // computer's stop bit can end just as the next byte begins, with no gap at all)
    end

    // the computer sending a byte, with its own clock
    integer k;
    task send(input [7:0] v);
        begin
            to_board = 0; #(host_bit_ns);
            for (k = 0; k < 8; k = k + 1) begin to_board = v[k]; #(host_bit_ns); end
            to_board = 1; #(host_bit_ns);
        end
    endtask

    // a button that bounces: it flickers a few times before it settles, both ways
    task button(input user, input v);
        if (user) btn_user = v; else btn_reset = v;
    endtask
    task press(input user, input integer hold_us, input integer bounces);
        integer i;
        begin
            for (i = 0; i < bounces; i = i + 1) begin button(user, 1); #(3_000 + 1_000 * i); button(user, 0); #(2_000); end
            button(user, 1); #(hold_us * 1000.0);
            for (i = 0; i < bounces; i = i + 1) begin button(user, 0); #(2_000); button(user, 1); #(3_000); end
            button(user, 0);
        end
    endtask

    // ── the LEDs ──
    always @(led) if (out_fd) $fdisplay(out_fd, "L %0d %06b", $time, led);

    // ── the script ──
    integer op, a1, a2, got_line, waited, steps = 0;
    initial begin
        out_fd = 0;
        if (!$value$plusargs("script=%s", script_name)) begin $display("no +script=FILE"); $finish; end
        if (!$value$plusargs("out=%s", out_name)) out_name = "board_out.txt";
        if (!$value$plusargs("host_ppm=%d", host_ppm)) host_ppm = 0;
        bit_ns = 1.0e9 / BAUD;
        host_bit_ns = bit_ns / (1.0 + host_ppm / 1.0e6);
        script_fd = $fopen(script_name, "r");
        out_fd = $fopen(out_name, "w");
        if (script_fd == 0 || out_fd == 0) begin $display("can't open the script or the output"); $finish; end
        $fdisplay(out_fd, "S %0d %0d %0d %0d", BAUD, KMAX, clk_ppm, host_ppm);
        // power comes on: the board is in reset for a few microseconds, and a real computer
        // only finds the board's USB serial port a while later
        #(100_000);
        forever begin
            got_line = $fscanf(script_fd, "%d %d %d\n", op, a1, a2);
            if (got_line != 3) op = 0;
            steps = steps + 1;
            case (op)
                1: send(a1);
                2: #(a1 * 1000.0);
                3: begin to_board = 0; #(a1); to_board = 1; #(host_bit_ns); end
                4: begin
                    waited = 0;
                    while (answers < a1 && waited < a2) begin #(1000); waited = waited + 1; end
                    if (answers < a1) $fdisplay(out_fd, "T %0d %0d", $time, a1);
                    #(host_bit_ns);                      // let the last stop bit finish
                end
                5: press(1'b0, a1, a2);
                6: begin frame_state = 0; end
                7: press(1'b1, a1, a2);
                8: $fdisplay(out_fd, "M %0d %0d", $time, a1);
                default: begin
                    #(bit_ns * 12);
`ifndef GATES
                    $fdisplay(out_fd, "X frame_errors %0d", dut.board.frame_errors);
                    $fdisplay(out_fd, "X noise %0d", dut.board.noise_count);
                    $fdisplay(out_fd, "X lost %0d", dut.board.lost);
                    $fdisplay(out_fd, "X fifo_peak %0d", dut.board.q_peak);
                    $fdisplay(out_fd, "X tpu_errors %0d", dut.board.errors);
`endif
                    $fdisplay(out_fd, "X answers %0d", answers);
                    $fdisplay(out_fd, "X steps %0d", steps);
                    $fdisplay(out_fd, "D %0d", $time);
                    $fclose(out_fd);
                    $display("virtual board: %0d steps, %0d answers, %0d us", steps, answers, $time / 1000);
                    $finish;
                end
            endcase
        end
    end
endmodule
