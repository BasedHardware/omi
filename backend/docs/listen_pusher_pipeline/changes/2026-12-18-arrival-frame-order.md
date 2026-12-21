# Keep arrival-estimated capture frames in order

Sessions without a capture timeline (multi-channel, custom STT) and legacy
Pusher windows stamped frame tables from arrival estimates. A packet burst
could place a frame before the previous frame's end, so routed or framed
custody rejected the pack with `capture frames overlap`.

Listen and Pusher now clamp only overlaps that would fail `validate_frames`
and compute every gap marker from the retained frame positions. Tolerated
overlap and capture-timeline frames keep their exact positions.
