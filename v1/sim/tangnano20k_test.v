`timescale 1ns/1ps
// ═════════════════════════════════════════════════════
// Hyperion on the Tang Nano 20K, in simulation:
// a 27 MHz clock, a byte sent over UART the way the
// computer would, and the answer read back.
// ═════════════════════════════════════════════════════
module tangnano20k_test;
    reg clk = 0;
    always #18.519 clk = ~clk;          // 27 MHz

    reg key_reset = 0, key_user = 0;
    reg uart_rx = 1;                    // idle high
    wire uart_tx;
    wire [5:0] led_n;

    hyperion_tangnano20k board (
        .clk(clk), .key_reset(key_reset), .key_user(key_user),
        .uart_rx(uart_rx), .uart_tx(uart_tx), .led_n(led_n)
    );

    localparam BIT = 234;               // clocks per bit: 27 MHz / 115200 baud
    integer i, j;
    reg [7:0] got;
    reg stop_ok;

    task send_byte(input [7:0] b);
        begin
            uart_rx = 0; repeat (BIT) @(posedge clk);                    // start bit
            for (i = 0; i < 8; i = i + 1) begin
                uart_rx = b[i]; repeat (BIT) @(posedge clk);             // LSB first
            end
            uart_rx = 1; repeat (BIT) @(posedge clk);                    // stop bit
        end
    endtask

    initial begin
        repeat (64) @(posedge clk);     // power-up reset finishes by itself
        // send and listen at the same time: Hyperion starts answering
        // before our stop bit is over, just like a real computer sees it
        fork
            send_byte(8'd5);
            begin
                @(negedge uart_tx);     // the answer's start bit
                repeat (BIT / 2) @(posedge clk);
                for (j = 0; j < 8; j = j + 1) begin
                    repeat (BIT) @(posedge clk);
                    got[j] = uart_tx;
                end
                repeat (BIT) @(posedge clk);
                stop_ok = uart_tx;
            end
        join
        repeat (4 * BIT) @(posedge clk);

        $display("══════════════════════════════════════════════════");
        $display("HYPERION on a Tang Nano 20K (27 MHz, 115200 baud)");
        $display("══════════════════════════════════════════════════");
        $display("  sent:     5");
        $display("  answer:   %0d (the core's language model gives 6)", got);
        $display("  stop bit: %b", stop_ok);
        $display("  LEDs:     %b (0 = on)", led_n);
        if (got == 8'd6 && stop_ok == 1'b1 && led_n[0] == 1'b0) begin
            $display("  byte in → Hyperion → byte out  ✓");
            $display("Hyperion on a Tang Nano 20K: working!");
        end else begin
            $display("  ✗ expected 6 back, a stop bit of 1 and the ready LED on");
        end
        $finish;
    end

    initial begin
        #20_000_000;                    // 20 ms: far longer than one byte each way
        $display("  ✗ no answer from the board");
        $display("Timeout");
        $finish;
    end
endmodule
