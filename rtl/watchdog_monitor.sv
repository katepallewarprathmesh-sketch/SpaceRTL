// watchdog_monitor: hardware watchdog and voter-discrepancy SEFI monitor.
// Trips (latched until arm_cmd_i is released) on:
//   - encoder dropout  : no reference edge for > 2*target_period + 64 cycles
//   - overspeed        : measured revolution period > 2*target_period
//   - latent voter fault: >= 4 discrepancies that PERSIST across a scrub cycle
//     (a corrected single-cycle upset is telemetry, not a storm; ADR-005)
module watchdog_monitor (
    input  wire        clk_sys,
    input  wire        rst_n,
    input  wire        arm_cmd_i,
    input  wire        pulse_i,
    input  wire        rev_done_i,
    input  wire [31:0] period_i,
    input  wire [31:0] target_period_i,
    input  wire        tmr_disagree_i,
    output wire        abort_o
);
    reg [31:0] wd_cnt_q;
    reg [7:0]  disc_cnt_q;
    reg        trip_q;
    reg        disc_prev_q;

    wire [31:0] wd_limit   = {target_period_i[30:0], 1'b0} + 32'd64;
    wire        dropout    = (wd_cnt_q > wd_limit);
    wire        overspeed  = rev_done_i && (period_i > {target_period_i[30:0], 1'b0});
    wire        storm      = (disc_cnt_q >= 8'd4);
    wire        trip_cond  = dropout || overspeed || storm;

    always @(posedge clk_sys) begin
        if (!rst_n) begin
            wd_cnt_q    <= 32'd0;
            disc_cnt_q  <= 8'd0;
            trip_q      <= 1'b0;
            disc_prev_q <= 1'b0;
        end else if (!arm_cmd_i) begin
            wd_cnt_q    <= 32'd0;
            disc_cnt_q  <= 8'd0;
            trip_q      <= 1'b0;
            disc_prev_q <= 1'b0;
        end else begin
            disc_prev_q <= tmr_disagree_i;
            if (pulse_i) begin
                wd_cnt_q <= 32'd0;
            end else if (wd_cnt_q != 32'hFFFF_FFFF) begin
                wd_cnt_q <= wd_cnt_q + 32'd1;
            end
            // a discrepancy that survives one scrub cycle is latent (not corrected)
            if (tmr_disagree_i && disc_prev_q && (disc_cnt_q != 8'hFF)) begin
                disc_cnt_q <= disc_cnt_q + 8'd1;
            end
            trip_q <= trip_q | trip_cond;
        end
    end

    assign abort_o = trip_q;
endmodule
