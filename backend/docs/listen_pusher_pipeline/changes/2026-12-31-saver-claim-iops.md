# Bound `ClaimAudio` page size, walk serialization, and empty-claim retry backoff

- **Date:** 2026-12-31
- **Area:** Go Batch playback audio saver (`backend-go/internal/adapters/sessionstore/audio_claim.go`, `backend/scripts/go_session_audio_worker.py`)

## Summary

Mitigates `prod-jobs` disk read IOPS saturation when `go-playback-saver` walks dense skipped/settled regions of the non-covering `session_audio_age` index:

1. **Per-replica walk serialization (`audio_claim.go`):** `audioWalk.acquire/release` serializes `ClaimAudio` walks to at most one active scan per `workerd` replica, preventing concurrent saver pods from scanning the identical cold prefix in parallel and letting waiting callers immediately inherit the advanced `p.from` cursor.
2. **Direct `sessions_pkey` retry claiming without cursor rewind (`audio_claim.go`, `audio_retry.go`, `audio.go`):** remembers up to 4,096 passed-over retrying sessions (`audio_retry_at > now`) from the already-materialized `waiting` CTE, evicts them immediately on `SettleAudio` when `audio_retry_at` clears (including tombstones surviving concurrent in-flight walks), and leases strictly-older (`written < p.from`) due retries directly via `claimAudioSQL` (`sessions_pkey` PK lookup, refreshing lease/backoff timestamps or evicting settled/deleted/refused rows via `sessions_pkey`) — eliminating 15-minute `p.from` rewinds over settled/skipped `session_audio_age` prefixes while preserving global oldest-first order (falling back to `retryFrom` only on cache overflow).
3. **Bounded page size & walk budget (`audio_claim.go`):** reduces `audioPageSQL` empty-page escalation from `8192` to `1024` rows and trims the per-call walk budget from `5s` to `1s` (keeping `audioPlaceLife` at `1h` so behind-cursor marks and restored owners are still rediscovered within an hour).
4. **Empty-claim backoff (`go_session_audio_worker.py`):** when `claim_audio` returns `claims=[]` with `more=True`, sleeps `5–10s` with jitter instead of `1s`, eliminating multi-pod empty-claim spin loops while keeping the `1s` cadence whenever work is claimed.

## Operator impact

- Zero SQL schema/index changes, zero flag changes, and fully compatible with existing `GO_BATCH_SAVE_SESSION_AUDIO=pull` rollout and oldest-first ordering.

## Verification

- `go test -race ./internal/adapters/sessionstore/...` (including `TestAudioClaimPlan`, `TestAudioClaimResumesAtPageBoundary`, `TestAudioClaimSerializesConcurrentWalksPerReplica`)
- `pytest -q backend/tests/unit/test_go_session_audio_worker.py backend/tests/unit/test_go_session_audio_saver_budget.py`
- `make preflight`
