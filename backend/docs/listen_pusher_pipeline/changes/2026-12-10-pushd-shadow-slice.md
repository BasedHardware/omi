# Go `cmd/pushd` shadow slice for the `listen -> pusher` WebSocket (PR #27948)

## What changed

Added the initial Go vertical slice for `backend-go/cmd/pushd` and `backend-go/internal/pushd`
mirroring the `/v1/trigger/listen` binary WebSocket wire protocol from `backend/routers/pusher.py`:

- Parses all six inbound opcodes (`100`–`105`) with Python-parity validation and emits byte-identical
  `201`, `202`, and `206` outbound frames.
- Preserves Python's bounded per-socket queues (50 transcripts, 100 speaker samples, 8 MiB / 20
  batches of optional audio for apps and webhooks) and process-scoped opcode-104 finalization drain.
- Bounds `client_kind` at query parse time to `utils/journey_metrics_contract.py`'s closed
  `CLIENT_KINDS` allowlist (`unknown` fallback) and serializes `beginDrain()` with socket
  registration under the server lifecycle mutex so no socket can register after shutdown snapshots
  open connections.

## Deliberate differences & rollout gates

- **Shadow-only in this slice:** no Helm chart, GKE Deployment, or `backend-listen` traffic routing
  changes are included. Live `prod-omi-pusher` traffic is untouched.
- **Adapters deferred to Slice 2:** real conversation finalization, speaker learning, private-cloud
  custody, settings reads, and outbound webhook/app delivery adapters follow in Slice 2 before any
  live or shadow traffic switch.
- **Pod memory sizing note before serve mode:** the 34 KiB/socket heap measurement covers sessions
  without slow optional-audio consumers (`Settings{}`). Before relying on a 256 MiB pod budget in
  serve mode, Slice 2 must add an optional-audio pod memory cap (or derive `maxSessions` from worst-case
  8 MiB optional-audio reservation) and re-measure with `PUSHD_SHADOW_AUDIO_APPS` /
  `PUSHD_SHADOW_WEBHOOK_SECONDS` enabled.
