# Batch worker admission and fetch waits

The worker reuses HTTP connections for Python admission and Go compute.
A mixed flight makes one immediate Go claim and uses the existing idle
backoff when both engines are empty. Parallel calls can move an owner
boundary to avoid splitting a group without increasing the call count.
The server overlaps the daily meter read with the restriction check for
one lease at a time. A restricted owner can now incur the meter read too.

Serial VAD can consume a ready owner head while another fetch is pending.
Packed segmentation and subsequent context, ASR and publication keep their
original order. The [dispatch check](../../stt-cap-dispatch.md) still runs
immediately before recognition. GPU ownership, lease checks, privacy checks,
funding, reservations, and the transactional seal stay in place.

No rollout settings change. Revert this change to restore prior scheduling
and transport. The loopback and barrier tests in the backend unit suite
demonstrate overlap and reuse. Fleet throughput still requires a matched run.
