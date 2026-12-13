# Allowance-held staging inputs join the staged-input age warning and day-59 backstop

**What changed.** Batch units parked by the monthly allowance (`allowance_held`, and `retry` with
`compute_decision={'outcome': 'held', 'reason': 'allowance_exhausted'}`) now count in
`omi_batch_held_oldest_age_seconds{leg="staged_input"}` and its 51-day `omi-batch-staged-input-age` warning.
The existing held dead-letter sweep reads four more indexed age streams for them. A hold still unreleased at day 59
becomes `state=dead`, `dead_letter_reason=input_expiring`, `input_expiring_leg=allowance`, and decrements
`allowance_holds.held_count`. Audio, attempt history and binding are retained. `redrive_staging_inputs.py --scope
allowance` releases a hold, before or after the terminal, only for an owner who is entitled again, behind the
existing privacy and content fences.

- A unit that was quarantined, then requeued by the nightly `held_expired` redrive, keeps `recovery_state='held'`.
  If the allowance gate then parks it, it is still classified by its allowance hold, so it keeps the age warning,
  the terminal and operator release.
- While an allowance index is missing or building, the timeliness sample skips only that stream, logs
  `reason=index_not_ready`, records a `firestore_read` fallback and sets
  `omi_batch_timeliness_scan_truncated{leg="staged_input"}`. Every other series keeps publishing. The sweep
  degrades the same way and keeps that stream's cursor.

**Why.** The staging bucket deletes objects at 60 days. Before this change an allowance hold older than that kept a
row claiming custody of audio that no longer existed, with no alert (#26154).

**Backstop only.** David ruled on 2026-12-01 that cloud-held audio is not deleted. The idle backlog lane
(SCA-6157 D, #27016) drains held audio once its capture month closes and promotes any hold at day 45. The day-59
terminal only records the loss explicitly if that lane is off or behind. It should never fire while lane D serves.

**Flag.** `BATCH_INPUT_EXPIRING_ENABLED` (default on) and the existing held-sweep kill switch. Off stops new
terminals and the urgency queries; existing terminal rows stay as they are.

**Rollout.** The release owner creates the new composite indexes in `firestore.indexes.json` and waits for READY
before this code serves.

**Runbook.** `backend/docs/runbooks/held-staging-inputs.md`, "Allowance holds: day 59 is a backstop".
