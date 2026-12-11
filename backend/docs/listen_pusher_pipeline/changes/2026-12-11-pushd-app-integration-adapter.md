# 2026-12-11 — pushd realtime app integration adapter

**What changed.** Added a default-off Go pushd adapter that forwards realtime
transcripts to backend-sync's private OIDC route. Python retains app lookup,
signed webhook delivery, health and usage writes, proactive processing, and
user-visible message effects. Redis request leases and effect records suppress
duplicates and fence late executor results; deletion checks fail closed. The Go
session assigns a stable request ID from its binary-generated session identity
and per-session sequence.

**Authorization and capacity gates.** Pushd remains at zero replicas and both
adapter gates default off. Live mode requires a dedicated OIDC caller identity,
explicit authorization approval, and headroom approval. The headroom bar is a
rolling 7-day p99.9 peak concurrency at or below 50% of measured free
backend-sync capacity. No traffic or deployment is included in this change.

**Verification.** The focused backend ownership/race suite and route census
passed (30 tests). `backend-go make check` passed vet, lint, architecture
checks and race tests. Firestore- and Redis-emulator-dependent Go tests were
skipped because those local emulators are not installed. Pushd Helm render
checks passed.
