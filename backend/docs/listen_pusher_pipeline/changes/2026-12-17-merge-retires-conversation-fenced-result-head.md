# 2026-12-17: the ordered merge retires a result head whose conversation was deleted

Fixes #28578. No switch: the change only ends a row the merge could never commit.

## Why

`OrderedMerge.commit_next` commits an owner's results from the head of the owner's pending rows. When a
catch-up row (`fresh_capture = False`) was already `result_ready` and its conversation was then deleted, or
its recording's sync policy changed, the commit transaction's privacy fence refused it with `BatchPrivacyBlocked`
on every attempt. The merge re-raised the fence and left the row `merge_pending`. Nothing else ends a
`result_ready` row: `quarantine_fenced` only revokes leased, retry, allowance-held and provider rows. So
every later catch-up row of that owner stayed behind it. Fresh captures still committed through
fresh-first, which hid the stall.

Production, 2026-12-14 (read-only): one sampled owner's 5-day-old head held 2,117 ready catch-up rows
(16.3 h of transcribed audio). The held re-offer logged `held_reoffer outcome=retry
exception_type=BatchPrivacyBlocked` 73 times in one hour, and `held_drain outcome=privacy_fenced
reason=conversation_deleted` 58 times in a day.

## What changed

- When the commit transaction's fence refuses the row it was writing for `conversation_deleted` or
  `recording_privacy_changed`, `commit_next` asks the store to retire that row and tries again in the same
  call. A run of such heads is retired at most `FENCED_HEAD_REVOKES_PER_CALL` (8) per call; past that the
  fence is re-raised as before and the next drain continues.
- `revoke_fenced_merge_head` (Firestore `database/batch_pipeline_recovery.py`, Postgres
  `PostgresStore`, simulator `SimStore`) rechecks the fence in its own transaction and only for a
  `result_ready`, `merge_pending` row. The recheck reads the same conversations as the commit fence
  (`batch_privacy_write_authority`): the row's `conversation_id` and its `capture_source_conversation_id`,
  so a head refused only through its capture source is retired too. It writes the same terminal disposition as `quarantine_fenced`:
  `state = privacy_blocked`, `merge_pending = false`, `privacy_blocked_at`. The result is never published,
  the document keeps its identity, and conversation erasure still owns its cleanup.
- What each reason covers, and what is lost:
  - `conversation_deleted`: the row's conversation (or its capture source) is tombstoned. Its ready result
    is dropped; erasure removes it anyway.
  - `recording_privacy_changed` is not only conversation-scoped. `recording_policy_denies`
    (`database/batch_account_authority_schema.py`) raises it for a record-lane (`batch_live_v1`)
    conversation that uses custom STT or whose own cloud sync is off, and also when the user turned cloud
    sync off for the whole account; a revoked pendant journal generation raises it as well. Under an
    account-level sync-off, every record-lane head of that owner is retired as the merge reaches it.
  - On either reason the ready result is dropped permanently: the row is terminal `privacy_blocked`, its
    transcript is never committed, and turning sync back on does not re-admit it. That is the same
    disposition `quarantine_fenced` already gives a leased or retry unit under the same fence.
- An owner-wide fence (`account_deleted`, `privacy_generation_changed`, `data_protection_changed`) or a
  structural one keeps the head and strict order exactly as before, since it refuses every row behind it
  too. A failed or declined revocation also re-raises the original fence.
- Log: `event=batch_merge outcome=fenced_head_revoked source=... reason=...` per retired head;
  `outcome=fenced_head_revoke_retry` when the store call fails.

Contract row: `batch:privacy_blocked` in `backend/utils/batch_pipeline/CONTRACT.md`.

## Evidence

- `backend/scripts/merge_fenced_result_head_emulator_test.py` (sim, Firestore emulator and Postgres; wired
  into `scripts/run-emulator-proofs.sh`): fails on `main` with `BatchPrivacyBlocked: conversation_deleted`
  on every backend, passes with this change.
- `backend/tests/unit/test_batch_pipeline_merge_fenced_result_head.py` and the
  `revoke_fenced_merge_head` cases in `backend/tests/unit/test_batch_pipeline_recovery_fence.py`.
