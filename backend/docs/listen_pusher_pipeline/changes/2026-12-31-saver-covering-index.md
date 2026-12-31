# Add covering Index-Only Scan `session_audio_age_cover` and blocked-batch saver backoff

- **Date:** 2026-12-31
- **Area:** Go Batch playback audio saver (`backend-go/internal/adapters/sessionstore/migrations/030_audio_age_cover.sql`, `audio_claim.go`, `backend/scripts/go_session_audio_worker.py`)

## Summary

Eliminates random `session_chunks` heap fetches during `ClaimAudio` age-index walks and prevents tight 1 s saver polling loops when every claimed session is blocked/deferred without progress:

1. **Covering partial index (`030_audio_age_cover.sql`, `audio_claim.go`):** adds manual-only migration `030_audio_age_cover.sql` validating `session_audio_age_cover` (`btree`, normalized key expression, `INCLUDE (uid, session_id, result_revision, object_generation, received_at)`, and exact partial predicate including `staging_purge_at IS NULL AND NOT COALESCE(metadata ? 'phone_retry_blocked', false)`). `audioWalk.hasCoverIndex` probes `pg_index` at most once per minute so `ClaimAudio` keeps the bounded post-`LIMIT` fallback (`audioPageSQL`) while `030` is absent and switches automatically (without restart) to `audioPageCoverSQL` (**Index-Only Scan**, `Heap Fetches: 0`) once `CREATE INDEX CONCURRENTLY` finishes.
2. **Optional deployment gate (`install_schema.go`, `store.go`):** marks `030_audio_age_cover.sql` as manual-only and optional until installed, so `workerd` deploys are never blocked before Release runs `CREATE INDEX CONCURRENTLY` outside a transaction.
3. **Blocked-batch worker backoff (`go_session_audio_worker.py`):** when every claimed session returns an unsettled `OWED` deferral (e.g. `blocked`) with no settled progress — whether `more=True` or a full `limit`-sized batch (`more=False`) — backs off `5–10s` with jitter instead of polling at `0–1s` (preserving `60–70s` error backoff when all claims raise and `1s` whenever work settles).

## Rollout note (non-transactional `CONCURRENTLY`)

1. On a populated database, build `session_audio_age_cover` **outside a transaction** with `CREATE INDEX CONCURRENTLY IF NOT EXISTS ...` **after** resizing `prod-jobs` disk and while `go-playback-saver` is at `0` pods.
2. Verify `pg_index.indisvalid = true` and `indisready = true`, then record `030_audio_age_cover.sql` via manual `workerd migrate`.
3. Once `session_audio_age_cover` is verified `VALID` in production, a small follow-up migration can drop the superseded non-covering `session_audio_age` index to keep write amplification flat.

## Verification

- `TestAudioClaimPlan` `EXPLAIN (ANALYZE, BUFFERS)` asserts `Index Only Scan using session_audio_age_cover` and `Heap Fetches: 0` (both custom & generic plans).
- `TestInstallMigrationLint` + `TestInstallSchema` verify `030_audio_age_cover.sql` is manual-only, optional while absent, and validated on install.
- `pytest -q backend/tests/unit/test_go_session_audio_worker.py` verifies `5–10s` backoff on blocked-only batches and `1s` when progress occurs.
