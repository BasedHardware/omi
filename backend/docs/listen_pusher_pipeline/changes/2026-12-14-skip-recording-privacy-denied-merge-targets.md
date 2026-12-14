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
- `database/conversations.py`: exclude `recording_policy_denies(conversation, user_sync_enabled)`
  rows in `eligible_merge_target` / `select_closest_conversation` and read `users/{uid}` lazily
  in `get_closest_conversation_to_timestamps` only when a `batch_live_v1` candidate needs account
  sync state.
- `utils/batch_pipeline/projection.py`: for ordinary sync units (`not record_origin`,
  `not native_record`, `not require_lineage_fence`), skip a dynamically discovered
  `context.target_id` that is denied by `recording_policy_denies` (falling back to
  `binding.target_conversation_id` or unbound temporal assignment) and mark surviving dynamically
  discovered targets with `_sync_discovered_target` for transactional re-verification.
- `utils/sync/assignment.py`: inside `assign_in_transaction`, lazily evaluate
  `recording_policy_denies` against `user_ref` under the same transaction so dynamically
  discovered targets, `choose_live_overlap`, temporal/donor candidate scans, and
  `bridge_pending` never pick, absorb, or target a denied `batch_live_v1` row; allow
  `privacy_replan` / `isolated_privacy_plan` for `recording_privacy_changed` refusals coming
  from candidate/donor `sync_merged_from` ancestry while keeping explicit targets, `record_origin`
  replacements, own anchors, and account/journal refusals strictly fail-closed.

## Invariants

- Explicit intake targets (`binding.target_conversation_id`), `record_origin=True` /
  `native_record=True` units, own retry anchors, and account/journal privacy fences are never
  bypassed and continue to refuse and hold cleanly.
- Denied `batch_live_v1` conversations are never mutated or absorbed by ordinary sync uploads.
- Zero new feature flags, Firestore indexes, or query shapes; zero extra reads when no
  `batch_live_v1` candidate is present.
