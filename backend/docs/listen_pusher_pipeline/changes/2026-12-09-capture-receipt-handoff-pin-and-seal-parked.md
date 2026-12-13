# Capture-receipt uploads: pin the WAL handoff off on backend; sweeper parks unsealable rows

SCA-7232 / SCA-7236 (capture-receipt 503s) and the `Record seals: backlog or stale sweeper` alert.

## Capture-receipt upload 503s

`POST /v2/capture-receipts/upload` is served by `backend`. Prod pins
`RECORD_WAL_HANDOFF_ENABLED` and `RECORD_WAL_HANDOFF_SETTLE_ENABLED` to `false` on `backend-sync` and
`backend-sync-backfill` (2026-11-30 handoff note: "code default on; production pinned off"), but `backend` never got
the pin, so it ran the code default (on). `_answer_registered_upload` therefore tried the exact-original handoff
on every new upload. In prod that handoff never succeeds:
`omi_record_wal_handoff_answers_total` read 90,203 `refused` and 0 `accepted`/`replayed` over 7 days, all on
`service_name=backend`. Each refusal returned the `record_capture_pending` 503 before the coverage check could run.
SCA-7276 attribution at 2026-12-09T12:32-12:38Z: 298 of 316 route 503s were on branch `exact_original_write`.

The fix pins both switches `false` on `backend`, which matches the other two upload hosts. New uploads take
the reviewed coverage path that `backend-sync` serves: a covered WAL gets its alias and receipt status, and an
uncovered one keeps the strict 503 with phone custody. No custody or retry contract changes. Accepted receipts,
status readers and erasure stay live. `tests/unit/test_record_wal_handoff_prod_pin.py` keeps the three hosts in
step. Rollback: delete the two lines in `deploy/runtime_env/prod.overlay.yaml` and regenerate.

Not fixed here, for the SCA-5807 owner to fix before any ramp: `check_owner_authority`
(`database/record_wal_handoff.py`) reads the conversation row from the `assert_batch_write_allowed` snapshot export.
With `bpp_owner_memo` enforcing in prod (enforce 100, shadow 0), an owner-memo hit exports no rows, so
`row == {}` and the handoff raises `HandoffConflict('native owner context changed')`. `batch_artifact_authorize`
already reads missing rows itself. Until that is fixed, turning the handoff on refuses every upload. The
coverage-recovery handoff (`admit_recovery=True`) runs regardless of the switch and still refuses the same way,
which does not change its answer (it stays the coverage 503).

## Record seal sweeper: parked rows

`backlog` and `oldest_unsealed_seconds` now count only the rows the sweeper can act on: bare-token rows, seal
candidates and rows over the seal cap. `upload_failed`, `no_tokens` and `privacy_refused` rows (deleted,
discarded or private sync off, at classification or from the seal's own privacy check) are reported as
`parked` and `oldest_parked_seconds`, and their disposition counts are unchanged. They are never cleared or
written. Before this change, 30-40-day-old parked rows kept both alert conditions firing on every healthy
hourly run, and row-level privacy refusals used up seal-cap slots ahead of sealable rows. See
`deploy/record-seal-sweeper/README.md`.
