// ═════════════════════════════════════════════════════
// HYPERION BOARD: the serial port (UART)
//
// The wire between the board's USB chip and the FPGA.
// Real wires aren't perfect, so the receiver is careful:
//
//   • every bit is read 3 times around its middle, and
//     the answer is what most of the 3 reads said
//     (one bad read can't flip a bit)
//   • a start bit has to still be there half a bit
//     later, or it was just noise on the wire
//   • a stop bit that isn't 1 is a "frame error":
//     the byte is thrown away and counted
//   • it's ready for the next byte from the middle of
//     the stop bit, so a computer whose clock runs a
//     few percent fast or slow still gets through
//
// 8 data bits, no parity, 1 stop bit (8N1), LSB first.
// ═════════════════════════════════════════════════════

module hb_uart_rx #(
    parameter CLKS_PER_BIT = 234            // clock / baud: 27 MHz / 115200
) (
    input            clk,
    input            reset,
    input            rx,                     // the wire (idle is 1)
    output reg [7:0] data = 0,
    output reg       valid = 0,              // 1 for one clock: data is a new byte
    output reg       frame_error = 0,        // 1 for one clock: a byte was garbled
    output reg       noise = 0               // 1 for one clock: a start bit that wasn't one
);
    localparam HALF = CLKS_PER_BIT / 2;
    localparam CW   = $clog2(CLKS_PER_BIT + 1);

    // two flip-flops, so a wire that changes at the wrong moment can't upset anything
    reg [2:0] sync = 3'b111;
    reg [2:0] last3 = 3'b111;                // the 3 newest reads of the wire
    always @(posedge clk) begin
        sync  <= {sync[1:0], rx};
        last3 <= {last3[1:0], sync[2]};
    end
    wire line = (last3[0] & last3[1]) | (last3[1] & last3[2]) | (last3[0] & last3[2]);   // what most said

    localparam IDLE = 2'd0, START = 2'd1, BITS = 2'd2, STOP = 2'd3;
    reg [1:0]    state = IDLE;
    reg [CW-1:0] count = 0;
    reg [2:0]    bitn = 0;
    reg [7:0]    shift = 0;

    always @(posedge clk) begin
        valid <= 1'b0;
        frame_error <= 1'b0;
        noise <= 1'b0;
        if (reset) begin
            state <= IDLE;
        end else case (state)
            IDLE: if (sync[2] == 1'b0) begin        // the wire went low: maybe a start bit
                count <= 0;
                state <= START;
            end
            START: if (count == HALF) begin         // the middle of the start bit
                count <= 0;
                bitn <= 0;
                if (line == 1'b0) state <= BITS;
                else begin noise <= 1'b1; state <= IDLE; end
            end else
                count <= count + 1'b1;
            BITS: if (count == CLKS_PER_BIT - 1) begin   // the middle of the next bit
                count <= 0;
                shift <= {line, shift[7:1]};
                bitn <= bitn + 1'b1;
                if (bitn == 3'd7) state <= STOP;
            end else
                count <= count + 1'b1;
            STOP: if (count == CLKS_PER_BIT - 1) begin   // the middle of the stop bit
                count <= 0;
                if (line == 1'b1) begin data <= shift; valid <= 1'b1; end
                else frame_error <= 1'b1;
                state <= IDLE;
            end else
                count <= count + 1'b1;
        endcase
    end
endmodule


module hb_uart_tx #(
    parameter CLKS_PER_BIT = 234
) (
    input        clk,
    input        reset,
    input  [7:0] data,
    input        valid,                     // a byte goes when valid and ready are both 1
    output       ready,
    output reg   tx = 1'b1                   // the wire (idle is 1)
);
    localparam CW = $clog2(CLKS_PER_BIT + 1);
    reg [CW-1:0] count = 0;
    reg [3:0]    bitn = 0;                   // 0: idle, 1: start, 2..9: data, 10: stop
    reg [8:0]    shift = 9'h1FF;

    assign ready = (bitn == 4'd0);

    always @(posedge clk) begin
        if (reset) begin
            bitn <= 0; tx <= 1'b1; count <= 0;
        end else if (bitn == 4'd0) begin
            tx <= 1'b1;
            if (valid) begin
                shift <= {data, 1'b0};       // start bit first, then the data, LSB first
                bitn <= 4'd1;
                count <= 0;
                tx <= 1'b0;
            end
        end else if (count == CLKS_PER_BIT - 1) begin
            count <= 0;
            if (bitn == 4'd10) begin
                bitn <= 4'd0;                // the stop bit is done
            end else begin
                shift <= {1'b1, shift[8:1]};
                tx <= (bitn == 4'd9) ? 1'b1 : shift[1];   // after the 8th data bit: the stop bit
                bitn <= bitn + 1'b1;
            end
        end else
            count <= count + 1'b1;
    end
endmodule
