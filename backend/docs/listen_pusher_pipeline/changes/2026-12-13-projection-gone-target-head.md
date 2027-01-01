# Projection heads whose output target is gone stop holding the owner (#28140)

On 2026-12-13 (prod Firestore `omi-uc1`, read-only), 117 owners (about 1%) had a projection watermark 16 or more
results behind, so ordered merge refused every new result for them. 15 of them were expired owner rows (the depth
hold reads them as 0). The other 114 heads were all `committed`, async and pending. None of their input
conversations had a deletion tombstone. Two refusals raised `ProjectionBlocked` at the head. A `ProjectionBlocked`
stops the owner walk with no bound, so the generic 24 h poison-head rule never sees it.

- **Shape (a), 41 heads: a racer waits on a canonical that can never be aliased.** A racer is a source-reuse job
  that computed its own result (`source_reuse_key`, no `source_alias`). `project_alias` raised
  `canonical source result not ready` on every pass, because `current()` accepted only a canonical with outcome
  `success` or `silence`. 32 heads (31 `no_recoverable_speech` racers, 1 `silence` racer) waited on a
  `no_recoverable_speech` canonical, which is terminal and ready. The other 9 had canonicals that will not become
  ready: 4 `persisted` for days with unready parts, 2 superseded, 2 whose output the user deleted, and 1 other.
  19 of the 41 owners had 10 or more racers queued behind the head.
- **Shape (b), 73 heads: the planned output is a deleted conversation.** The assignment plan (target or donor)
  hit a deleted conversation, so `validate_plan` refused with `conversation_deleted`. The no-text deletion
  disposition was attempted next, and it refused with `privacy disposition requires a source deletion tombstone`,
  because none of the row's own inputs is deleted. Prod logs show the refusal at the session's output branch
  (`batch_pipeline_projection_session.py`, the `else` after the input guard).

## What changes

- **Empty racer alias (shape a, a real bug).** `current(..., empty_racer=True)` also accepts a
  `no_recoverable_speech` canonical, only for a racer whose own result is `silence` or `no_recoverable_speech`.
  Neither side has a transcript, so the alias receipt is the ordinary no-text `source_alias` receipt and nothing is
  lost. A `no_recoverable_speech` racer must first carry the terminal-empty evidence its own projection requires
  (`recovery_version` 1, a valid recovery payload, finite audio seconds within 0.1 s): `projection_park.empty_evidence`.
  `project_racer_alias` reads that payload only after a first alias pass without it waits, so a replay or an alias
  onto a canonical with text never reads storage. A payload that cannot be read or parsed is no evidence. A transient read
  error (the walk's own `projection_exception_transient` kinds) decides nothing: the head is not parked on that
  turn and the next turn reads again. Only the last pass records the wait (`alias_wait`, follow-up hint), so a racer that aliases
  on the second pass records none. A `silence` racer needs no evidence, as in its own projection.
  Counted as `omi_batch_pipeline_source_reuse_total{event="empty_alias"}`. A racer with its own transcript still
  never aliases an empty canonical.
- **Gone-target park (`utils/batch_pipeline/projection_park.py`).** A walk head refused with
  `CanonicalSourceUnavailable` (a racer only, never an accepted alias) or `DeletedTargetRefused` (output deleted,
  inputs live) takes the existing `quarantine_held` disposition. Three conditions apply. The row was committed at
  least 24 h earlier (`PARK_AGE_SECONDS`, the same bound as `PROJECTION_HEAD_RETRY_SECONDS`, measured from the
  immutable `committed_at` so a run of refusing rows drains in one walk). The row is pending, with no parts, not
  redriven and not shadow. The hold transaction reruns `prepare` (binding, ledger owner, input privacy, predecessor)
  and rechecks the refusal itself. For `deleted_target`, the session's own privacy guard must still refuse the
  conversation as `conversation_deleted`. A restored, redirected-live or briefly missing conversation passes the
  guard, so the row keeps its ordinary wait. A `deleted_target` refusal from one part of a multipart result never
  parks: the other parts plan their own outputs. For `canonical_source_unavailable`, the source row must still
  belong to another segment, the canonical must have settled (upload complete, job `committed`, no resumable
  privacy hold, a settled ledger when `BATCH_SOURCE_RACER_UNSETTLED_LEDGER_ENABLED` is off, projection and every
  receipt neither pending nor persisted) and `current()` must still return nothing. A canonical that is still
  finishing is waited on, however old the racer is. A privacy refusal keeps its own disposition.
- **Privacy hold after a release.** A privacy hold on a released row (`projection_redriven_at`) no longer names it
  as the owner watermark. The release already moved the chain past it, so the old write rewound the watermark
  behind rows projected since and stalled the walk.
- **What the park writes.** The hold never claims the row's source-reuse range (`claim()` runs before the
  quarantined disposition is set, so a claim would mark an incomplete canonical that later racers wait on forever).
  The quarantined receipt, the owner watermark, job `recovery_state: held`, ledger
  `quarantined_segment_ids`, and `projection_park_reason` (`canonical_source_unavailable` or `deleted_target`) on
  the result row. It writes no conversation and never claims the canonical's source range. The result, its
  artifact and the audio stay for reviewed recovery, as with every `quarantine_held` row. Release re-drives a held
  row only into a live, completed binding target (`_target_restorable`). Every conversation write still passes the
  privacy guard, which refuses a tombstoned or deleted conversation, so a parked row can never recreate or restore
  a conversation the user deleted.
- **Telemetry.** `omi_batch_pipeline_projection_head_parked_total{reason}` (two values). Kept by the
  `omi_batch_pipeline_.*` scrape rule on every Cloud Run service. One warning line with no identifiers:
  `event=batch_projection action=head_park outcome=quarantine_held reason=<reason> age_hours=<n>`. Plus
  `omi_fallback_total{component="sync_dispatch",from_mode="batch",to_mode="held",reason="unavailable",outcome="degraded"}`.
- **Kill switch.** `BATCH_PIPELINE_PROJECTION_GONE_TARGET_HEAD_ENABLED`, default on. False restores the
  indefinite wait and the old `current()` outcome set for new heads. It is forward-only: rows already held stay
  held with their advanced watermark, and existing empty alias receipts stay settled.

## Not covered

- 14 shape (b) heads refused with `LIVE_TARGET_NOT_PERSISTED` (binding target missing). The existing 24 h
  poison-head bound already holds these, and they had been refused for less than 24 h.
- 3 heads refused with `recording_privacy_changed`, and the 2 racers whose canonical output the user deleted. Both
  stop as `privacy_blocked`, a separate class.
- Already parked rows are not released by this change. Recovery stays operator-reviewed.
- The 4 racers behind a canonical `persisted` for days with unready parts: a persisted canonical may still finish,
  so the racer keeps waiting.
- A multipart result whose later part plans into a deleted conversation after an earlier part persisted.
- Merge-side: the fresh-first merge transaction stops at a fresh candidate whose target is tombstoned, before any
  result row exists. That is a merge stage blocker, not a projection head.

Tests: `tests/unit/test_batch_projection_gone_target_head.py`.
