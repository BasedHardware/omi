# Unclaimed free-tier allowance_held audio expires at day 60 (SCA-6157)

## What changed

David Zhang authorized 60-day server-side expiry for unclaimed free-tier
`allowance_held` audio that stays parked after a usage-month rollover
(`event:ev-b0911b15627430e5ea3f`, SCA-6157 comment
`01a2571b-6843-7416-bbdf-ac6c5b921941`). A plain month rollover does not release
the hold. An authority change (plan, grant, paid coverage, or support credit)
still does.

At day 59 the job enters `dead/input_expiring` (`input_expiring_leg=allowance`).
Amended 2026-12-09 (David Zhang, `event:ev-aaef4ec48f9f24cb584b`): instead of a
whole-bucket day-60 Delete, the prod batch staging bucket transitions objects
`>= 128 KiB` to `COLDLINE` at day 60 (`soft_delete: 0` intact) so held `#27639`
speech and legal holds are not silently deleted; explicit user/account erasure
still deletes immediately. The phone keeps the local copy (#26970). Idle workers
drain closed-month held audio when spare capacity exists (#27016). Mobile UI
copy is SCA-7497.

The production retention contract names this cohort as the `allowance_held`
hold. Its floor is 53 days plus the 7-day margin, matching the 60-day Coldline
boundary (and still flooring any future Delete).

## Rollout

`BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED` is on in every environment ahead of
the 2027-01-01 rollover. The idle-backlog switches stay off. This note records
the retention ruling.
