# Preserve the production Pusher custody compression rollback

The production Pusher Helm values and runtime manifest pin
`AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED=false` so a redeploy preserves the
SCA-2304 rollback after the enabled canary missed its latency gate. New eligible
Pusher custody writes retain PCM16. Listen keeps lossless compression enabled.
Durable custody, receipt and sample integrity checks, and playback of existing
FLAC objects still apply.

Release verifies the Pusher pin on the serving revision. Re-enabling requires a
scoped Release decision and qualification on the enabled Pusher path. Start
the 30-minute canary after confirming the serving flag. Require at least 100
timed representation calls, ten verified FLAC outcomes, positive committed
FLAC archive-byte growth, and clean latency and integrity guards. If a rollback
guard trips, restore `false` through the audited config path with custody enabled.

[Pipeline contract](../audio-custody-and-playback.md#durable-audio-outbox-default-on) ·
[Canary and rollback runbook](../../runbooks/audio-durable-outbox.md)
