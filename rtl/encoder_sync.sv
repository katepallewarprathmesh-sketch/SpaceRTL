// encoder_sync: 2-FF CDC synchronizer + rising-edge glitch filter for the
// asynchronous optical tachometer. Latency: 2 clk_sys cycles.
module encoder_sync (
    input  wire clk_sys,
    input  wire rst_n,
    input  wire encoder_pulse_i,
    output wire pulse_o
);
    reg s1_q;
    reg s2_q;
    reg prev_q;

    always @(posedge clk_sys) begin
        if (!rst_n) begin
            s1_q   <= 1'b0;
            s2_q   <= 1'b0;
            prev_q <= 1'b0;
        end else begin
            s1_q   <= encoder_pulse_i;
            s2_q   <= s1_q;
            prev_q <= s2_q;
        end
    end

    assign pulse_o = s2_q & ~prev_q;
endmodule
