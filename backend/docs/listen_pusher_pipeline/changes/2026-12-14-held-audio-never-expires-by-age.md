# Held and parked audio no longer expires by age (#27930)

## What changed

The batch staging bucket stopped deleting `owners/` audio by age on 2026-12-10: day 60 is now a move to
Coldline. The server still gave up on a held piece at day 59. The sweep wrote `dead/input_expiring`, and a
parked piece (`quarantine_parked`) could not be released from day 59 on, although the audio was still there.

One check, `utils/batch_pipeline/input_retention.py:age_deleted`, now decides whether an age can end an input.
It is true only for `session-staging/`, the prefix the bucket still deletes by age.

- `allowance_held`, exhausted-allowance `retry`, GPU `held`/`failed_held` and assignment holds never become
  `dead/input_expiring` by age. Their release paths are unchanged.
- `quarantine_parked` can be parked and released at any age.
- A provider hold keeps its configured re-check window at any age. Before, it fell to a 2 h re-check from day 58.
  A lost wake for a `funding_hold` or `vendor_hold` row is recovered past day 60, and an abandoned provider
  attempt on kept audio can still fail over.
- The retention contract lists `allowance_held` with no day limit, so an age Delete that could reach held audio
  fails the lifecycle check.
- The Go mirrors (`DecideHeldExpiry`, `retainedInput`) follow the same rule.

This replaces the day-59 server expiry of [2026-12-08](2026-12-08-allowance-held-60-day-retention.md).

## Unchanged

Upload admission at 60 days, `LIFECYCLE_DAYS`, the Coldline transition, the 51-day warning, the 7-day
`held_expired` rule with its nightly redrive, the age gate for provider rows that are not holds, privacy
erasure, and the day-59 terminal for `session-staging/`. No bucket, flag, index or data change.

## Rollout

On with the deploy. There is no new flag. Rows already in `dead/input_expiring` keep their manual exits.
See the [runbook](../../runbooks/held-staging-inputs.md#held-and-parked-audio-does-not-expire-by-age) and the
[contract](../record-seal-and-scheduling.md#held-staging-input-expiry).
