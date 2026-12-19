# One-time capped stale-orphan pilot

SCA-6701 adds a separate opt-in `pilot` mode for the existing durable
`SERVER_RECOVERY` finalizer. The kill switch defaults on within this mode.
Outstanding admissions ramp from one to five to ten after one and five
verified heals. A failed recovery stops new reservations. A complete status-only
scan stages one globally oldest-first cohort, bounded at 5,000 rows and 1.5
million scanned rows. The persisted cohort boundary prevents a restart or
redeploy from selecting a second batch.

Every admission reserves its configured per-row liability against the $100
all-in cap before the row-count cap is checked. Gateway accounting must be
enabled and feature calls routed through the gateway. Missing prices or an
unreadable cost meter stop admission. Notes, downstream model calls,
diarization and speaker embeddings are attributed per row. The $0.02 notes
target is not a per-admission ceiling. The manifest stores each row's identity,
admission time, cost by call type and before/after Home visibility. Refusal
reasons and admitted, healed and failed totals stay with the durable pilot
record.

No production read or arming is part of this change. Rollback is
`SELFHEAL_PILOT_ENABLED=false`; already-dispatched finalization jobs remain
owned by their existing worker. See the [lifecycle contract](../conversation-lifecycle.md#one-time-capped-stale-orphan-pilot).
