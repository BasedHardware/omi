# One upload age limit on every upload host

`backend` serves `POST /v2/capture-receipts/upload` but had no `SYNC_BACKFILL_MAX_AGE_SECONDS`. It ran the
30-day code default while `backend-sync` admits 60 days in production, and the phone treats the refusal
(422 `backfill_lookback_exceeded`) as final.

`backend`, `backend-integration` and `backend-listen` now carry the same value as `backend-sync`: 60 days in
production, 30 days on dev. The code default is unchanged. `tests/unit/test_upload_age_limit_parity.py` fails
when a service that serves an upload route has a shorter limit than `backend-sync`.

Rollout: the Cloud Run services take it with their next deploy, `backend-listen` with its next Helm roll.
Rollback: in one change, set only the production entries of `backend`, `backend-integration` and `backend-listen` to
`'2592000'` and revert the new parity test, or move traffic to the previous revision. Leave `backend-sync` at 60 days.
Deleting an entry would leave the served value in place.

Contract: [two-lane offline sync](../../runbooks/sync-two-lane.md).
