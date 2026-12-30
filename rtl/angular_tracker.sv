// angular_tracker: fixed-point period and angular-acceleration estimator.
// phase_o counts clk_sys cycles since the last encoder reference edge.
module angular_tracker (
    input  wire        clk_sys,
    input  wire        rst_n,
    input  wire        pulse_i,
    output wire [31:0] phase_o,
    output wire [31:0] period_o,
    output wire [31:0] accel_o
);
    reg [31:0] cnt_q;
    reg [31:0] period_q;
    reg [31:0] accel_q;

    always @(posedge clk_sys) begin
        if (!rst_n) begin
            cnt_q    <= 32'd0;
            period_q <= 32'd0;
            accel_q  <= 32'd0;
        end else if (pulse_i) begin
            cnt_q    <= 32'd0;
            period_q <= cnt_q;
            accel_q  <= cnt_q - period_q;
        end else begin
            cnt_q    <= cnt_q + 32'd1;
        end
    end

    assign phase_o  = cnt_q;
    assign period_o = period_q;
    assign accel_o  = accel_q;
endmodule
