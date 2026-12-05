`timescale 1ns/1ps
// ═════════════════════════════════════════════════════
// The board's serial port, checked against a messy
// world: a computer whose clock runs fast or slow,
// bytes sent back to back, noise on the wire, a byte
// with a bad stop bit, and the transmitter's timing.
// ═════════════════════════════════════════════════════
module uart_tb;
    localparam CPB = 27;                 // clocks per bit: 27 MHz at 1,000,000 baud
    localparam real CLK_NS = 37.037;     // 27 MHz
    reg clk = 0;
    always #(CLK_NS / 2.0) clk = ~clk;

    reg reset = 1;
    reg line = 1;                        // the wire into the receiver
    wire [7:0] rx_data;
    wire rx_valid, rx_frame_error, rx_noise;
    hb_uart_rx #(.CLKS_PER_BIT(CPB)) rx (.clk(clk), .reset(reset), .rx(line),
        .data(rx_data), .valid(rx_valid), .frame_error(rx_frame_error), .noise(rx_noise));

    reg  [7:0] tx_data = 0;
    reg        tx_valid = 0;
    wire       tx_ready, tx_wire;
    hb_uart_tx #(.CLKS_PER_BIT(CPB)) tx (.clk(clk), .reset(reset), .data(tx_data), .valid(tx_valid),
        .ready(tx_ready), .tx(tx_wire));

    // what the receiver got
    reg [7:0] got [0:1023];
    integer n_got = 0, n_frame = 0, n_noise = 0;
    always @(posedge clk) begin
        if (rx_valid) begin got[n_got] <= rx_data; n_got <= n_got + 1; end
        if (rx_frame_error) n_frame <= n_frame + 1;
        if (rx_noise) n_noise <= n_noise + 1;
    end

    integer fails = 0, i, b, start_got;
    real bit_ns;
    reg [7:0] sent [0:1023];

    // the computer sends one byte; its bits last bit_ns, which may be a little off
    task send(input [7:0] v, input stop);
        begin
            line = 0; #(bit_ns);
            for (b = 0; b < 8; b = b + 1) begin line = v[b]; #(bit_ns); end
            line = stop; #(bit_ns);
            line = 1;
        end
    endtask

    task burst(input real error_pct, input integer n);
        integer bad;
        begin
            bit_ns = CPB * CLK_NS / (1.0 + error_pct / 100.0);   // a faster computer: shorter bits
            start_got = n_got;
            for (i = 0; i < n; i = i + 1) begin sent[i] = $random; send(sent[i], 1'b1); end   // back to back
            #(bit_ns * 4);
            bad = 0;
            if (n_got - start_got != n) bad = 1;
            else for (i = 0; i < n; i = i + 1) if (got[start_got + i] !== sent[i]) bad = bad + 1;
            if (bad) begin
                $display("  ✗ a computer %0.1f%% off: %0d bytes came, %0d wrong", error_pct, n_got - start_got, bad);
                fails = fails + 1;
            end else
                $display("  ✓ a computer %0.1f%% off: %0d bytes back to back, all right", error_pct, n);
        end
    endtask

    // the transmitter: is every bit exactly CPB clocks, with the right value?
    reg [7:0] heard;
    integer t0, t_bit, bad_timing;
    task listen(output [7:0] v);
        begin
            @(negedge tx_wire);
            t0 = $time;
            #(CPB * CLK_NS * 1.5);
            for (b = 0; b < 8; b = b + 1) begin v[b] = tx_wire; #(CPB * CLK_NS); end
            if (tx_wire !== 1'b1) bad_timing = bad_timing + 1;     // the stop bit
        end
    endtask

    initial begin
        $display("══════════════════════════════════════════════════");
        $display("HYPERION BOARD: the serial port");
        $display("══════════════════════════════════════════════════");
        repeat (5) @(posedge clk);
        reset = 0;
        repeat (5) @(posedge clk);

        burst(0.0, 64);
        burst(3.0, 64);
        burst(-3.0, 64);
        burst(1.5, 64);
        burst(-1.5, 64);

        // noise while the wire is quiet: short dips must not become bytes
        bit_ns = CPB * CLK_NS;
        start_got = n_got;
        for (i = 0; i < 20; i = i + 1) begin
            line = 0; #(CLK_NS * (1 + (i % 4)));      // 1 to 4 clocks low
            line = 1; #(bit_ns * 3);
        end
        if (n_got != start_got || n_noise < 15) begin
            $display("  ✗ noise: %0d bytes appeared, %0d dips caught", n_got - start_got, n_noise); fails = fails + 1;
        end else
            $display("  ✓ 20 noise dips: no bytes, %0d caught as noise", n_noise);

        // a one-clock spike right in the middle of a data bit: 2 of the 3 reads still win
        start_got = n_got;
        line = 0; #(bit_ns);                               // start bit
        for (b = 0; b < 8; b = b + 1) begin
            line = ~b[0];                                  // 0x55, LSB first: 1, 0, 1, 0, ...
            if (b == 3) begin                              // bit 3: a spike of the wrong value, mid-bit
                #(bit_ns / 2.0); line = b[0]; #(CLK_NS); line = ~b[0]; #(bit_ns / 2.0 - CLK_NS);
            end else
                #(bit_ns);
        end
        line = 1; #(bit_ns * 3);
        if (n_got - start_got != 1 || got[start_got] !== 8'h55) begin
            $display("  ✗ a spike in a bit changed the byte (got %0d bytes, %h)", n_got - start_got, got[start_got]); fails = fails + 1;
        end else
            $display("  ✓ a spike in the middle of a bit: the byte is still 55");

        // a bad stop bit: thrown away and counted
        start_got = n_got;
        i = n_frame;
        send(8'hA5, 1'b0);
        #(bit_ns * 4);
        if (n_got != start_got || n_frame != i + 1) begin
            $display("  ✗ a bad stop bit: %0d bytes, %0d frame errors", n_got - start_got, n_frame - i); fails = fails + 1;
        end else
            $display("  ✓ a bad stop bit: thrown away, counted as a frame error");
        burst(0.0, 8);                                     // and the next bytes are fine

        // the transmitter, timed bit by bit
        bad_timing = 0;
        for (i = 0; i < 16; i = i + 1) begin
            fork
                begin
                    @(negedge clk); tx_data = 8'h30 + i * 7; tx_valid = 1;
                    while (!tx_ready) @(negedge clk);     // ready is steady at a falling edge
                    @(negedge clk); tx_valid = 0;         // the rising edge in between took it
                end
                begin
                    listen(heard);
                    if (heard !== (8'h30 + i * 7)) bad_timing = bad_timing + 1;
                end
            join
        end
        if (bad_timing) begin $display("  ✗ the transmitter: %0d bytes wrong", bad_timing); fails = fails + 1; end
        else $display("  ✓ the transmitter: 16 bytes, every bit on time");

        // the transmitter into the receiver: bytes go round
        start_got = n_got;
        for (i = 0; i < 32; i = i + 1) begin
            sent[i] = $random;
            fork
                begin
                    @(negedge clk); tx_data = sent[i]; tx_valid = 1;
                    while (!tx_ready) @(negedge clk);
                    @(negedge clk); tx_valid = 0;
                end
                begin
                    // the wire from the transmitter goes straight into the receiver
                    @(negedge tx_wire);
                    repeat (CPB * 10) begin line = tx_wire; @(posedge clk); end
                    line = 1;
                end
            join
        end
        repeat (CPB * 4) @(posedge clk);
        b = 0;
        for (i = 0; i < 32; i = i + 1) if (got[start_got + i] !== sent[i]) b = b + 1;
        if (n_got - start_got != 32 || b) begin
            $display("  ✗ round the loop: %0d bytes, %0d wrong", n_got - start_got, b); fails = fails + 1;
        end else
            $display("  ✓ round the loop: 32 bytes out of the transmitter and into the receiver");

        if (fails == 0) $display("Hyperion board UART working!");
        else $display("  ✗ %0d checks failed", fails);
        $finish;
    end

    initial begin
        #20_000_000;
        $display("  ✗ the UART test never finished");
        $display("Timeout");
        $finish;
    end
endmodule
