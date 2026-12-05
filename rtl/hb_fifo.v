// ═════════════════════════════════════════════════════
// HYPERION BOARD: a FIFO (first in, first out)
//
// A waiting line for bytes. The computer can send the
// next command while Hyperion is still busy with the
// last one: the bytes wait here instead of getting lost.
// 512 bytes fit, in one of the chip's block RAMs.
//
// in:  a byte goes in when in_valid is 1 and it isn't full
//      (a byte that comes when it's full is dropped and
//      counted: overflow is 1 for that clock)
// out: the oldest byte is at out_data while out_valid is
//      1; it leaves when out_ready is 1 too
// ═════════════════════════════════════════════════════

module hb_fifo #(
    parameter DEPTH = 512                // a power of 2
) (
    input            clk,
    input            reset,
    input      [7:0] in_data,
    input            in_valid,
    output           full,
    output reg       overflow = 0,
    output reg [7:0] out_data = 0,
    output reg       out_valid = 0,
    input            out_ready,
    output reg [$clog2(DEPTH):0] peak = 0   // the most bytes that were ever waiting
);
    localparam AW = $clog2(DEPTH);
    reg [7:0]  mem [0:DEPTH-1];
    reg [AW:0] wptr = 0, rptr = 0;

    wire [AW:0] used  = wptr - rptr;              // bytes in the RAM (not counting out_data)
    assign full       = (used == DEPTH);
    wire        empty = (used == 0);
    // fetch the next byte when out_data is free, or leaving this clock
    wire        fetch = !empty && (!out_valid || out_ready);

    always @(posedge clk) begin
        overflow <= 1'b0;
        if (reset) begin
            wptr <= 0; rptr <= 0; out_valid <= 1'b0; peak <= 0;
        end else begin
            if (in_valid) begin
                if (!full) begin
                    mem[wptr[AW-1:0]] <= in_data;
                    wptr <= wptr + 1'b1;
                end else
                    overflow <= 1'b1;
            end
            if (fetch) begin
                out_data <= mem[rptr[AW-1:0]];
                rptr <= rptr + 1'b1;
            end
            out_valid <= fetch | (out_valid & ~out_ready);
            if (used > peak) peak <= used;
        end
    end
endmodule
