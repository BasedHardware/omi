# L1 evidence judgements

The [trial switch](../conversation-lifecycle.md#l1-evidence-trial) defaults off.
The existing L1 call can return `owner_voice` and `support` per candidate.
Only `asserted` bypasses the spec pattern. Both arms enforce identity duration and speaker checks. `not_literal` and `unclear` are dropped.
Missing and unknown values retain the usual rules. `not_owner` can withdraw owner attribution.
Duplicate checks and checkpoint reuse stay unchanged.

## Release controls

After separate approval, the extraction workers and memory API must share the switch, stage and Redis.
The switch alone leaves everyone on the original path. Release owns the Redis permit
`memory-l1-judgements-v1:<OMI_ENV_STAGE>:start`, a fresh Unix start second with a seven-day TTL.
A missing, invalid, future, unreadable or seven-day-old permit disables the trial.
Deleting the permit or disabling the switch stops new assignments. In-flight calls keep their arm.
No automatic restart or ramp occurs.

Treatment uses the first 5% of `cohort_bucket(uid, 'memory-l1-judgements-v1')`,
rounded down to whole 32-bit buckets. The rest are concurrent controls.
`python -m evals.memory_accuracy.gate` instead uses the switch directly for synthetic data and
disables checkpoint reads, speaker evidence reads and trial accounting.

## Automatic rollback

Every 24 hours from the permit start defines a capture window. For each arm, count distinct
users with successful replacements, including empty results, and newly observed committed IDs.
Count a saved item once if edited or deleted by ID through the v3 API within 24 hours of saving.
Batch deletes count. Account-wide wipes and changes through other interfaces are excluded.
Redis stores hashed IDs, timestamps and counts under the permit and start second, expiring with the trial.

Before serving treatment, compare completed windows after their full follow-up day. With at least
100 users per arm and 100 control saves, revoke the permit if the same condition holds on two
consecutive days.

- Saves per user fall at least 20% below control.
- The share edited or deleted rises at least two percentage points above control, with at least 100 treatment saves.

The earliest regression decision is 72 hours after start. Missing counters in either arm revoke the permit
as soon as a window matures (48 hours). An observed zero is valid. Inspect `event=l1_trial_rollback` for the reason
and both days' counts (users, saves, changed for treatment then control). Watch
`omi_fallback_total` with `from_mode=l1_trial` for missing measurements. A measurement failure leaves user operations intact and attempts to revoke the matching permit.
If Redis is unreachable, assignments fall back to control. Stop the trial on
`event=l1_trial_revoke_unavailable` or other evidence of incomplete measurement.
