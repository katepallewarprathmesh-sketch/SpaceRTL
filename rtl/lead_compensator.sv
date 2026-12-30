// lead_compensator: Q16.16 elastic-lag + actuator-delay lead calculator.
// fire_phase = target_period - actuator_lag - SYNC_COMP - elastic_lead
// elastic_lead = (accel * K_ELASTIC) >>> 16   (K_ELASTIC = 0.05 in Q16.16)
// The release-phase target is latched once per revolution (rev_done_i), so it
// is a stable per-revolution parameter rather than a per-cycle pipeline stage.
module lead_compensator (
    input  wire        clk_sys,
    input  wire        rst_n,
    input  wire [31:0] target_period_i,
    input  wire [15:0] actuator_lag_i,
    input  wire [31:0] accel_i,
    input  wire        rev_done_i,
    output wire [31:0] fire_phase_o
);
    localparam signed [15:0] K_ELASTIC_Q16 = 16'sd3277;
    localparam [31:0]        SYNC_COMP     = 32'd3;

    wire signed [47:0] lead_prod    = $signed(accel_i) * $signed(K_ELASTIC_Q16);
    wire signed [31:0] elastic_lead = lead_prod[47:16];

    reg [31:0] fire_phase_q;

    always @(posedge clk_sys) begin
        if (!rst_n) begin
            fire_phase_q <= 32'd0;
        end else if (rev_done_i) begin
            fire_phase_q <= target_period_i - {16'd0, actuator_lag_i} - SYNC_COMP - elastic_lead;
        end
    end

    assign fire_phase_o = fire_phase_q;
endmodule
