# Unclaimed free-tier allowance_held audio expires at day 60 (SCA-6157)

## What changed

David Zhang authorized 60-day server-side expiry for unclaimed free-tier
`allowance_held` audio that stays parked after a usage-month rollover
(`event:ev-b0911b15627430e5ea3f`, SCA-6157 comment
`01a2571b-6843-7416-bbdf-ac6c5b921941`). A plain month rollover does not release
the hold. An authority change (plan, grant, paid coverage, or support credit)
still does.

At day 59 the job enters `dead/input_expiring` (`input_expiring_leg=allowance`).
At day 60 the batch staging bucket lifecycle deletes the staged object. The
phone keeps the local copy (#26970). Idle workers drain closed-month held audio
when spare capacity exists (#27016). Mobile UI copy is SCA-7497.

The production retention contract names this cohort as the `allowance_held`
hold. Its floor is 53 days plus the 7-day margin, which equals the authorized
day-60 delete.

## Rollout

`BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED` stays off until the coordinated B+D
activation. This note records the retention ruling. It does not turn the switch
on.
