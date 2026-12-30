// blackbox_fifo: 64-entry CRC-8 protected forensic freeze ring buffer.
// Each entry = {record[45:0], crc8(record)[7:0]} (54 bits).
// record = {MET[31:0], fsm_state[2:0], tmr_alert, abort, release_fire,
//           phase[7:0]}.
// Recording runs every clk_sys cycle until a FIRE or ABORT event, then 16
// post-event cycles are captured and the ring freezes (frozen_o asserted).
module blackbox_fifo (
    input  wire        clk_sys,
    input  wire        rst_n,
    input  wire [31:0] met_i,
    input  wire [2:0]  state_i,
    input  wire        tmr_alert_i,
    input  wire        abort_i,
    input  wire        fire_i,
    input  wire [7:0]  phase_i,
    output wire        frozen_o
);
    localparam integer DEPTH  = 64;
    localparam integer ENTRY  = 54;
    localparam integer POST   = 16;

    reg [DEPTH*ENTRY-1:0] ring_q;
    reg [5:0]             wr_ptr_q;
    reg [4:0]             post_cnt_q;
    reg                   frozen_q;

    wire [45:0] rec = {met_i, state_i, tmr_alert_i, abort_i, fire_i, phase_i};

    function [7:0] crc8_46;
        input [45:0] d;
        integer i;
        reg [7:0] c;
        reg fb;
        begin
            c = 8'h00;
            for (i = 45; i >= 0; i = i - 1) begin
                fb = c[7] ^ d[i];
                c  = {c[6:0], 1'b0};
                if (fb) c = c ^ 8'h07;
            end
            crc8_46 = c;
        end
    endfunction

    wire [7:0]  rec_crc = crc8_46(rec);
    wire [53:0] entry   = {rec, rec_crc};
    wire        event_q = fire_i | abort_i;

    // Per-entry write enables (generate keeps the loop index out of the netlist).
    genvar g;
    generate
        for (g = 0; g < DEPTH; g = g + 1) begin : g_entry
            always @(posedge clk_sys) begin
                if (rst_n && !frozen_q && (wr_ptr_q == g)) ring_q[g*ENTRY +: ENTRY] <= entry;
            end
        end
    endgenerate

    always @(posedge clk_sys) begin
        if (!rst_n) begin
            wr_ptr_q   <= 6'd0;
            post_cnt_q <= 5'd0;
            frozen_q   <= 1'b0;
        end else if (!frozen_q) begin
            wr_ptr_q <= wr_ptr_q + 6'd1;
            if (event_q || (post_cnt_q != 5'd0)) begin
                if (post_cnt_q == POST) frozen_q <= 1'b1;
                else post_cnt_q <= post_cnt_q + 5'd1;
            end
        end
    end

    assign frozen_o = frozen_q;
endmodule
