# Keep empty Listen archive frames on the capture clock

Arrival jitter could place a zero-sample row after the next decoded frame's
projected start. The [as-captured archive](../audio-custody-and-playback.md#as-captured-archive)
then rejected the frame table with `capture frames overlap`.

Listen now timestamps empty rows at the projected capture end. Before the
first decoded frame, an empty row sets a lower bound on the first audio
anchor. Sessions without a capture timeline still use arrival time.

This ships with the Listen receiver and changes no flags or rollout percentages.
See [PR #29061](https://github.com/BasedHardware/omi/pull/29061) and the
[clock regression cases](../../../tests/unit/test_listen_capture_frame_clock.py).
