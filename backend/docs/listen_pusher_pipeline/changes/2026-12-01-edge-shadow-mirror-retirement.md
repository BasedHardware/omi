# Listen edge-shadow mirror retired

Plan D D2 let listen copy a uid-hash cohort's raw client frames and its VAD gate's window probabilities to the
Rust `listen-edge` service at `/v1/shadow`, for a decode and VAD agreement readout. The cohort percent
`EDGE_SHADOW_PERCENT` defaulted to 0 and production listen ran it at 0. `listen-edge` was never deployed, so no
session was ever mirrored. The owner ruled the flag retired on 2026-11-17.

Listen no longer has a mirror. The receiver does not open one, the VAD gate carries no edge tap, and the live
session no longer attaches one to a new gate. `EDGE_SHADOW_PERCENT`, `EDGE_SHADOW_URL` and `EDGE_SHADOW_TOKEN`
are retired, and so is the `omi_listen_edge_shadow_sessions_total` counter. Audio capture, the capture timeline,
the gate's speech decisions, provider sends, custody and upload are unchanged: the mirror only read copies of them.

The Rust edge service and its chart stay. Its `/v1/shadow` endpoint now has no caller.
