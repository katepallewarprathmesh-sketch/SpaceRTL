// kinetic_release_ctrl: SpinLaunch-inspired kinetic release controller.
// Top-level reference flight controller (see spec section 4.2).
//
// Latency budget (clk_sys = 100 MHz, 10 ns per cycle):
//   encoder sync : 2 cycles   (CDC uncertainty)
//   phase/lead   : calibrated by SYNC_COMP in lead_compensator
//   output voter : 1 cycle
module kinetic_release_ctrl (
    input  wire        clk_sys,
    input  wire        rst_n,
    input  wire        encoder_pulse_i,
    input  wire        arm_cmd_i,
    input  wire [31:0] target_period_i,
    input  wire [15:0] actuator_lag_i,
    output wire        release_fire_o,
    output wire        abort_safe_o,
    output wire        tmr_fault_alert_o,
    output wire        blackbox_frozen_o
);
    wire        pulse;
    wire [31:0] phase;
    wire [31:0] period;
    wire [31:0] accel;
    wire [31:0] fire_phase;
    wire [2:0]  fsm_state;
    wire        rpm_lock;
    wire        phase_lock;
    wire        tmr_disagree;
    wire        wd_abort;
    wire        fire;

    reg         rev_done_q;
    reg [31:0]  met_q;

    encoder_sync u_sync (
        .clk_sys       (clk_sys),
        .rst_n         (rst_n),
        .encoder_pulse_i(encoder_pulse_i),
        .pulse_o       (pulse)
    );

    angular_tracker u_trk (
        .clk_sys (clk_sys),
        .rst_n   (rst_n),
        .pulse_i (pulse),
        .phase_o (phase),
        .period_o(period),
        .accel_o (accel)
    );

    lead_compensator u_lead (
        .clk_sys         (clk_sys),
        .rst_n           (rst_n),
        .target_period_i (target_period_i),
        .actuator_lag_i  (actuator_lag_i),
        .accel_i         (accel),
        .rev_done_i      (rev_done_q),
        .fire_phase_o    (fire_phase)
    );

    multi_inhibit_fsm u_fsm (
        .clk_sys         (clk_sys),
        .rst_n           (rst_n),
        .arm_cmd_i       (arm_cmd_i),
        .rev_done_i      (rev_done_q),
        .period_i        (period),
        .target_period_i (target_period_i),
        .fire_phase_i    (fire_phase),
        .phase_i         (phase),
        .abort_i         (wd_abort),
        .release_fire_o  (fire),
        .state_o         (fsm_state),
        .rpm_lock_o      (rpm_lock),
        .phase_lock_o    (phase_lock),
        .tmr_disagree_o  (tmr_disagree)
    );

    watchdog_monitor u_wd (
        .clk_sys         (clk_sys),
        .rst_n           (rst_n),
        .arm_cmd_i       (arm_cmd_i),
        .pulse_i         (pulse),
        .rev_done_i      (rev_done_q),
        .period_i        (period),
        .target_period_i (target_period_i),
        .tmr_disagree_i  (tmr_disagree),
        .abort_o         (wd_abort)
    );

    blackbox_fifo u_bb (
        .clk_sys     (clk_sys),
        .rst_n       (rst_n),
        .met_i       (met_q),
        .state_i     (fsm_state),
        .tmr_alert_i (tmr_disagree),
        .abort_i     (wd_abort),
        .fire_i      (fire),
        .phase_i     (phase[7:0]),
        .frozen_o    (blackbox_frozen_o)
    );

    always @(posedge clk_sys) begin
        if (!rst_n) begin
            rev_done_q <= 1'b0;
            met_q      <= 32'd0;
        end else begin
            rev_done_q <= pulse;
            met_q      <= met_q + 32'd1;
        end
    end

    assign release_fire_o     = fire;
    // FSM sits in ABORT (100) or an illegal code: safe sink, report abort.
    wire fsm_abort = (fsm_state == 3'b100) || (fsm_state == 3'b010) || (fsm_state == 3'b101);
    assign abort_safe_o       = wd_abort | fsm_abort;
    assign tmr_fault_alert_o  = tmr_disagree;
endmodule
