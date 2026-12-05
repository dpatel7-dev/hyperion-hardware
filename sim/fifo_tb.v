`timescale 1ns/1ps
// ═════════════════════════════════════════════════════
// The board's FIFO: thousands of bytes in and out at
// random moments, every one checked in order. Then it
// is filled right up, one byte too many (it must be
// dropped and counted), and emptied again.
// ═════════════════════════════════════════════════════
module fifo_tb;
    localparam DEPTH = 64;
    reg clk = 0;
    always #5 clk = ~clk;

    reg        reset = 1;
    reg  [7:0] in_data = 0;
    reg        in_valid = 0, out_ready = 0;
    wire       full, overflow, out_valid;
    wire [7:0] out_data;
    wire [6:0] peak;
    hb_fifo #(.DEPTH(DEPTH)) dut (.clk(clk), .reset(reset), .in_data(in_data), .in_valid(in_valid),
        .full(full), .overflow(overflow), .out_data(out_data), .out_valid(out_valid), .out_ready(out_ready), .peak(peak));

    reg [7:0] model [0:65535];
    integer head = 0, tail = 0, fails = 0, overflows = 0, i, pushed = 0, popped = 0;
    reg push_chance_hi = 0;

    // the checker: every byte that leaves must be the oldest one the model has
    always @(posedge clk) begin
        if (!reset && out_valid && out_ready) begin
            if (out_data !== model[tail[15:0]]) begin
                fails = fails + 1;
                if (fails < 5) $display("  ✗ byte %0d came out as %h, should be %h", tail, out_data, model[tail[15:0]]);
            end
            tail = tail + 1; popped = popped + 1;
        end
        if (!reset && in_valid && !full) begin model[head[15:0]] = in_data; head = head + 1; pushed = pushed + 1; end
        if (overflow) overflows = overflows + 1;
    end

    initial begin
        $display("══════════════════════════════════════════════════");
        $display("HYPERION BOARD: the FIFO");
        $display("══════════════════════════════════════════════════");
        repeat (3) @(negedge clk);
        reset = 0;
        // random in, random out, sometimes faster in, sometimes faster out
        for (i = 0; i < 20000; i = i + 1) begin
            @(negedge clk);
            if (i % 2000 == 0) push_chance_hi = ~push_chance_hi;
            in_valid  = push_chance_hi ? (($random & 3) != 0) : (($random & 3) == 0);
            in_data   = $random;
            out_ready = push_chance_hi ? (($random & 3) == 0) : (($random & 3) != 0);
            if (full) in_valid = 0;            // a polite sender waits while it's full
        end
        @(negedge clk); in_valid = 0; out_ready = 1;
        repeat (DEPTH + 5) @(negedge clk);
        if (fails == 0 && pushed == popped && pushed > 5000)
            $display("  ✓ %0d bytes in and out, all in order (the most waiting at once: %0d)", popped, peak);
        else begin
            $display("  ✗ %0d in, %0d out, %0d wrong", pushed, popped, fails); fails = fails + 1;
        end

        // fill it right up, then one byte too many
        out_ready = 0;
        for (i = 0; i < DEPTH + 1; i = i + 1) begin
            @(negedge clk); in_valid = 1; in_data = i;
        end
        @(negedge clk); in_valid = 1; in_data = 8'hEE;     // too many: this one is dropped
        @(negedge clk); in_valid = 0;
        @(negedge clk);
        // DEPTH in the RAM + 1 waiting at the output = DEPTH + 1 kept; the byte after that is dropped
        if (overflows != 1 || !full) begin
            $display("  ✗ full: %0d bytes dropped, full is %b", overflows, full); fails = fails + 1;
        end else
            $display("  ✓ full: the byte that didn't fit was dropped and counted");
        out_ready = 1;
        repeat (DEPTH + 5) @(negedge clk);
        if (pushed != popped || out_valid) begin
            $display("  ✗ emptying it: %0d in, %0d out", pushed, popped); fails = fails + 1;
        end else
            $display("  ✓ emptied: every byte that went in came out, in order");

        if (fails == 0) $display("Hyperion board FIFO working!");
        $finish;
    end
endmodule
