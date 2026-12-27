# Accounts in the refused-upload measurement

The [existing measurement](2026-12-24-refused-speech.md) still samples 5% of Go-pinned accounts
and 6% of their upload groups. The background worker reuses the same time spans. Sampling, reads
of recordings, speech detection, the phone's response and the off switch stay unchanged.

Use the latest `refused_speech_go_totals` per `phone_id` with the fields below. These are snapshots.
An account can occur in both groups, so do not add them. Use `same` for session mismatches.
The v2 window starts at rollout. Earlier sums lack gap information. Existing retry markers still apply.

- `sampled_accounts` includes admitted samples that could not be measured. The existing `accounts`
  field counts accounts with a successful measurement.
- `fully_covered_accounts` requires every observed group to have continuous audio coverage for
  every decoded interval. Even one missing frame or one unknown result excludes the account.
  Matching times alone cannot establish matching audio, successful storage, or what remains on a phone.
- `speech_over_10s_accounts` counts accounts above ten cumulative seconds of uncovered speech
  including uncertain clock edges. The existing detector skips gaps shorter than two seconds.
- `unknown_accounts` counts accounts with an inconclusive sample, including measurement failures.
  These accounts can also have measured speech. Busy workers, missing clocks, retries and the daily
  cap remain in the file counters only. An upload never offered to the worker is outside this estimate.

Redis retains the existing per-account audio and speech sums only for measured accounts. A bounded
bitmap per group uses 20 bits of the same hash to select a byte. Sticky bits record coverage, gaps
and unknowns. Collisions can lower the estimates. Groups still require ten measured accounts and
report at most every ten minutes. The bitmap expires alongside the sums on 2027-01-09 at 00:00 UTC.
