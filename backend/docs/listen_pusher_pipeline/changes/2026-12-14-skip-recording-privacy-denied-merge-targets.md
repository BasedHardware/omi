# Skip recording-policy-denied `batch_live_v1` merge candidates during ordinary sync projection

## Problem

On 2026-12-14 (read-only audit of frozen projection heads), 53 pending `backend-sync` heads
(out of 55 accounts with `private_cloud_sync_enabled=False` and an adjacent `batch_live_v1`
conversation; 2 were already legitimately privacy-held `record_origin=True` units) looped
indefinitely on `BatchPrivacyBlocked('recording_privacy_changed')`:

1. An ordinary `backend-sync` unit (`record_origin=False`, `native_record=False`, no denied
   intake target) passed `ProjectionSession.prepare()` because none of its own inputs was a
   `batch_live_v1` row.
2. During assignment, dynamic target/candidate discovery (`resolve_context`, live overlap
   discovery, temporal candidate lookup, or donor ancestry) selected an adjacent `batch_live_v1`
   conversation denied by `recording_policy_denies(row, user_sync_enabled)`.
3. `ProjectionSession.validate_plan()` refused the plan with
   `BatchPrivacyBlocked('recording_privacy_changed')`.
4. `@settle_refusals(assignment=True)` attempted `projection_privacy.hold()`, whose
   `_prepare_privacy()` checks only the unit's own inputs and outputs; those passed, raising
   `ProjectionBlocked('privacy refusal no longer applies')` and falling through to an infinite
   retry loop without advancing the owner watermark.

## Change

- `database/batch_pipeline_privacy.py`: attach `conversation_id=conversation_id` to
  `BatchPrivacyBlocked('recording_privacy_changed')` in `_verify_conversation_ids`, matching
  `conversation_deleted` without changing the exception message or log fields.
- `database/conversations.py`: opt-in `exclude_recording_denied: bool = False` (default `False` so
  non-fenced callers — `safety_wal_coverage`, `late_audio`, and `legacy_segment_core` — keep exact
  base behavior) on `get_closest_conversation_to_timestamps` and `assign_sync_conversation`, plus
  `get_closest_fenced_conversation_to_timestamps` for fenced projector calls. Reads `users/{uid}`
  lazily only when a non-row-denied `batch_live_v1` candidate appears, and catches
  `SyncDiscoveredTargetDenied` in `assign_sync_conversation` to clear `target_id`, re-run
  `_unbound_candidate_id` + `discover_live_candidates`, and retry once.
- `utils/batch_pipeline/projection.py`: extract `_resolve_part_context` with zero pre-transaction
  reads; for ordinary sync units (`not record_origin`, `not native_record`,
  `not require_lineage_fence`), stamp discovered `context.target_id != binding.target_conversation_id`
  with `_sync_discovered_target` so the assignment transaction handles row/account/ancestor denials.
  Call `get_closest_fenced_conversation_to_timestamps` and pass `exclude_recording_denied=True` from
  `assign_parts`.
- `utils/sync/assignment.py`: gate recording-policy filtering behind `exclude_recording_denied=True`
  inside `assign_in_transaction`; raise `SyncDiscoveredTargetDenied` when a discovered target is
  denied directly or via ancestry; exclude denied `batch_live_v1` rows from `choose_live_overlap`,
  donor scans, and `bridge_pending`; allow bounded `privacy_plan` replans around denied
  candidate/donor ancestry or a plain own anchor carrying a denied ancestor; isolate instead of
  overwriting an existing tombstone/row; and preserve `privacy_excluded` through `privacy_plan` on
  stamp-gap reroutes.

## Invariants

- Explicit intake targets (`binding.target_conversation_id`, `work_item.conversation_id`,
  `capture_source_conversation_id`) pointing to a denied `batch_live_v1` row (directly or via
  redirect), `record_origin=True` / `native_record=True` units, `require_lineage_fence=True`
  repairs, denied own retry anchors, and account/journal refusals (`conversation_id=None`) fail
  closed and never bypass privacy fences. Explicit plain targets or own plain anchors carrying a
  denied `batch_live_v1` ancestor in `sync_merged_from` replan or isolate around the denied
  ancestry without modifying any denied row or overwriting any tombstone.
- Denied `batch_live_v1` conversations are never mutated or absorbed by ordinary sync uploads;
  discovered plain or allowed targets incur zero extra Firestore reads (one lazy `users/{uid}` read
  occurs only when a non-row-denied `batch_live_v1` candidate is inspected, plus one retry pass on
  `SyncDiscoveredTargetDenied`).
- No feature flags, Firestore indexes, or query shape changes added.
