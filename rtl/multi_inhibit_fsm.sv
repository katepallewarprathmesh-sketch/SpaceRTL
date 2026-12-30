// multi_inhibit_fsm: SAFE -> RPM_LOCK (INHIBIT_1) -> PHASE_LOCK (INHIBIT_2)
//                    -> FIRE_WINDOW_VALID -> FIRED, with ABORT as the safe sink.
//
// release_fire_o is driven by a triplicated register set (fire_a/b/c) that is
// majority-voted at the output. A release command can only be generated in
// FIRE_WINDOW_VALID with both inhibit flags latched, so no single-bit upset in
// SAFE can produce an uncommanded release.
//
// State encoding (one-bit Hamming distance from SAFE only reaches
// RPM_LOCK, ABORT or an illegal code, never FIRE_WINDOW_VALID):
//   SAFE=000  RPM_LOCK=001  PHASE_LOCK=011  FIRE_WINDOW=111
//   ABORT=100 FIRED=110     illegal codes (010,101) decode to ABORT.
module multi_inhibit_fsm (
    input  wire        clk_sys,
    input  wire        rst_n,
    input  wire        arm_cmd_i,
    input  wire        rev_done_i,
    input  wire [31:0] period_i,
    input  wire [31:0] target_period_i,
    input  wire [31:0] fire_phase_i,
    input  wire [31:0] phase_i,
    input  wire        abort_i,
    output wire        release_fire_o,
    output wire [2:0]  state_o,
    output wire        rpm_lock_o,
    output wire        phase_lock_o,
    output wire        tmr_disagree_o
);
    localparam [2:0] S_SAFE   = 3'b000;
    localparam [2:0] S_RPM    = 3'b001;
    localparam [2:0] S_PHASE  = 3'b011;
    localparam [2:0] S_FIRE   = 3'b111;
    localparam [2:0] S_ABORT  = 3'b100;
    localparam [2:0] S_FIRED  = 3'b110;

    localparam [31:0] RPM_TOL   = 32'd8;     // +/- cycles around target period
    localparam [31:0] WINDOW    = 32'd24;    // FIRE window half-width (cycles)

    reg [2:0] state_q;
    reg [1:0] rpm_ok_cnt_q;
    reg       rpm_lock_q;
    reg       phase_lock_q;
    reg       fire_a_q;
    reg       fire_b_q;
    reg       fire_c_q;

    // ---- combinational checks -------------------------------------------
    wire signed [31:0] rpm_err = $signed(period_i) - $signed(target_period_i);
    wire rpm_ok = (rpm_err <= $signed(RPM_TOL)) && (rpm_err >= -$signed(RPM_TOL));

    wire [31:0] win_lo  = fire_phase_i - WINDOW;
    wire [31:0] win_hi  = fire_phase_i + WINDOW;
    wire in_window  = (phase_i >= win_lo) && (phase_i <= win_hi);
    wire past_window = (phase_i > win_hi);
    wire exact_match = (phase_i == fire_phase_i);

    wire fire_cmd = (state_q == S_FIRE) && rpm_lock_q && phase_lock_q &&
                    exact_match && arm_cmd_i && !abort_i;

    // ---- state machine ----------------------------------------------------
    reg [2:0] state_n;
    reg       rpm_lock_n;
    reg       phase_lock_n;
    reg [1:0] rpm_ok_cnt_n;

    always @(*) begin
        state_n      = state_q;
        rpm_lock_n   = rpm_lock_q;
        phase_lock_n = phase_lock_q;
        rpm_ok_cnt_n = rpm_ok_cnt_q;
        case (state_q)
            S_SAFE: begin
                rpm_lock_n   = 1'b0;
                phase_lock_n = 1'b0;
                rpm_ok_cnt_n = 2'd0;
                if (arm_cmd_i && !abort_i) state_n = S_RPM;
            end
            S_RPM: begin
                if (!arm_cmd_i) begin
                    state_n = S_SAFE;
                end else if (abort_i) begin
                    state_n = S_ABORT;
                end else if (rev_done_i) begin
                    if (rpm_ok) begin
                        if (rpm_ok_cnt_q == 2'd2) begin
                            rpm_lock_n = 1'b1;               // INHIBIT_1 satisfied
                            state_n    = S_PHASE;
                        end else begin
                            rpm_ok_cnt_n = rpm_ok_cnt_q + 2'd1;
                        end
                    end else begin
                        rpm_ok_cnt_n = 2'd0;
                    end
                end
            end
            S_PHASE: begin
                if (!arm_cmd_i) begin
                    state_n = S_SAFE;
                end else if (abort_i || past_window || rev_done_i) begin   // new revolution = window missed
                    state_n = S_ABORT;
                end else if (in_window) begin
                    phase_lock_n = 1'b1;                     // INHIBIT_2 satisfied
                    state_n      = S_FIRE;
                end
            end
            S_FIRE: begin
                if (!arm_cmd_i) begin
                    state_n = S_SAFE;
                end else if (abort_i || (past_window && !exact_match) || rev_done_i) begin
                    // a new reference revolution starts before the release fired: missed window -> ABORT
                    state_n = S_ABORT;
                end else if (fire_cmd) begin
                    state_n = S_FIRED;
                end
            end
            S_FIRED: begin
                if (!arm_cmd_i) state_n = S_SAFE;
            end
            S_ABORT: begin
                if (!arm_cmd_i) state_n = S_SAFE;
            end
            default: begin
                state_n = S_ABORT;                           // illegal code -> safe sink
            end
        endcase
    end

    always @(posedge clk_sys) begin
        if (!rst_n) begin
            state_q      <= S_SAFE;
            rpm_ok_cnt_q <= 2'd0;
            rpm_lock_q   <= 1'b0;
            phase_lock_q <= 1'b0;
            fire_a_q     <= 1'b0;
            fire_b_q     <= 1'b0;
            fire_c_q     <= 1'b0;
        end else begin
            state_q      <= state_n;
            rpm_ok_cnt_q <= rpm_ok_cnt_n;
            rpm_lock_q   <= rpm_lock_n;
            phase_lock_q <= phase_lock_n;
            fire_a_q     <= fire_cmd;
            fire_b_q     <= fire_cmd;
            fire_c_q     <= fire_cmd;
        end
    end

    // ---- triplicated output voter ----------------------------------------
    assign release_fire_o  = (fire_a_q & fire_b_q) | (fire_b_q & fire_c_q) | (fire_a_q & fire_c_q);
    assign tmr_disagree_o  = (fire_a_q ^ fire_b_q) | (fire_b_q ^ fire_c_q);
    assign state_o         = state_q;
    assign rpm_lock_o      = rpm_lock_q;
    assign phase_lock_o    = phase_lock_q;
endmodule
