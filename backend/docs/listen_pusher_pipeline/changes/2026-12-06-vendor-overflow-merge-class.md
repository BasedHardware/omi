# A unit moved to a vendor takes the vendor route's merge class

Code only. No flag, setting or rollout is new, and nothing already held is released.

## What was wrong

The ordered merge commits a provider-route row only when it is stamped `fresh_capture`; any other
provider row is held with the provider backlog (`merge._backlog_held`,
[hold](2026-11-13-provider-backlog-hold.md)). The two admissions stamp that class on different bars:
GPU admission within ten minutes of the capture's end (`FRESH_CAPTURE_LAG_SECONDS`), provider admission
within a day (`provider_fresh_capture_lag_seconds`), because a held provider row has no other way to
commit.

The overflow pump ([one rule](2026-11-30-batch-vendor-overflow-one-rule.md)) moved a waiting GPU unit to
a vendor and kept its GPU stamp. A unit uploaded more than ten minutes after capture was therefore
transcribed by the vendor and then held: paid for and never merged. The owner's earliest pending row is
the merge head, so the owner's later catch-up rows, GPU ones included, wait behind it.

Production, read-only, 2026-12-06: of 8,000 moved units sampled a day or more after their move, 1,136
were fresh and all committed; 6,864 were not and all were still `result_ready` with `merge_pending`.
3,164 of those (46%, 441 owners) had been uploaded within a day of capture, so a vendor start at
admission would have stamped them fresh.

## What changed

- `overflow_pump.move_in_transaction` writes the merge class provider admission writes for the same
  upload: `fresh_capture` on the unit's own admission lag against the provider bar, and `late_upload`
  when that lag is over ten minutes, so assignment-conflict handling still treats it as backfill. The
  time spent waiting for the GPU is not part of the lag.
- `overflow_pump.movable` refuses a unit that would not be fresh on the vendor route while the provider
  backlog is held. The pump takes it out of its scan and it stays on the GPU, where its result is not
  held by that rule.
- `config.batch_pipeline.provider_backlog_held` is the one definition of "the hold applies", read by
  the merge and the pump.

## Limits

- Units already moved and held are not touched; releasing them is the metered release's job.
- A moved unit behind an older held provider row of the same owner now commits fresh-first, as a
  provider admission of the same upload does. A unit that stays on the GPU is a catch-up row and still
  waits behind such a head (the hold's documented limit).
- More units stay on the GPU: in the sample above 3,700 of the 6,864 late units the pump moved (54%)
  were uploaded more than a day after capture.

## Coverage

`tests/unit/test_batch_vendor_overflow_pump.py`: a unit uploaded an hour late moves and carries
`fresh_capture` and `late_upload`, and the merge's own predicate does not hold it; a unit past the
provider bar stays `ready` on the GPU, unstamped, with no slot taken; with merge membership off the GPU
class decides; with the backlog released a late unit moves as catch-up.

[Runbook](../../runbooks/batch-vendor-routing-capacity.md#overflow-when-the-gpu-floor-is-full).
