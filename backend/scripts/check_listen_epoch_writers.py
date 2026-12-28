"""Static inventory of writers that a live listen socket must hear about (SCA-6366).

The listen socket caches its conversation row and re-reads it when the Redis
epoch for that row changes (``database.conversation_epoch``). Any code that can
change the row's existence, ``status``, a closed flag or the producer token
while a socket holds it must bump the epoch around its commit, or be classified
here as not reachable for a live row, with the reason read from the code.

The scan is structural and errs toward flagging: a function (nested functions
fold into their enclosing top-level function or method) is a candidate when
it, in a module that addresses conversation rows, both performs a Firestore
write and names a watched field in a dict literal or subscript store, merges a
module-local helper's watched dict fields into a transaction update payload,
or calls ``delete`` on something that names a conversation. Every candidate must be in
``INVENTORY``; every ``bump`` entry's owner must call
``bump_conversation_epoch``; stale entries fail too. More indirect payloads can
still escape this structural scan; production shadow
(``omi_listen_epoch_shadow_total{outcome="missed"}``) is the backstop for those.
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOTS = ('backend/database', 'backend/routers', 'backend/services', 'backend/utils')
EPOCH_MODULE = 'backend/database/conversation_epoch.py'
WATCHED_FIELDS = frozenset(
    {
        'status',
        'deleted',
        'discarded',
        'is_locked',
        'deferred',
        'finalization_job_id',
        'server_batch_audio_closed',
        'listen_batch_producer',
    }
)
# ``config.listen_reconnect.FIELD`` is the producer map; modules address it by constant.
PRODUCER_FIELD_NAMES = frozenset({'FIELD', 'config.FIELD', 'listen_reconnect.FIELD'})
CONVERSATION_MODULE_MARKERS = (
    "'conversations'",
    '"conversations"',
    'conversations_collection',
    'conversations_db',
    'conversation_ref',
    'listen_reconnect',
    'conversation',
)
WRITE_METHODS = frozenset({'update', 'set', 'create', 'update_conversation'})
DELETE_METHODS = frozenset({'delete', 'recursive_delete'})
BUMP_HELPERS = frozenset({'bump_conversation_epoch', 'bump_conversation_epochs'})
# Text pre-filter: a unit without one of these attribute calls cannot be a candidate.
WRITE_CALL = re.compile(r'\.\s*(?:' + '|'.join(sorted(WRITE_METHODS | DELETE_METHODS)) + r')\b')

BUMP = 'bump'
NOT_LIVE = 'not_live'


@dataclass(frozen=True)
class Writer:
    """``kind`` is BUMP or NOT_LIVE. A BUMP entry names the function that wraps the commit."""

    kind: str
    reason: str
    bump_owner: str | tuple[str, ...] | None = None

    def owners(self, key: str) -> tuple[str, ...]:
        if self.bump_owner is None:
            return (key,)
        return (self.bump_owner,) if isinstance(self.bump_owner, str) else self.bump_owner


def _writer(kind: str, reason: str, bump_owner: str | tuple[str, ...] | None = None) -> Writer:
    return Writer(kind, reason, bump_owner)


# Keys are ``<path>::<function>`` (methods as ``Class.method``). Reasons cite the code at e66e84f2a4f.
# not_live: the write targets another document, is fenced on a non-live status, only touches
# fields the socket does not watch, or is the socket's own lease renewal.
INVENTORY: dict[str, Writer] = {
    'backend/scripts/repair_live_archive.py::Recording.repair': _writer(
        BUMP,
        'The operator commits words and visibility under the same epoch fence as claim and undo.',
        'backend/scripts/repair_live_archive.py::Recording.commit',
    ),
    'backend/database/action_item_refresh.py::carry_touched': _writer(
        NOT_LIVE,
        "Moves tasks between two conversations. 'deleted' is written on task rows only. On a conversation row it touches the task receipt and nothing a socket reads.",
    ),
    'backend/database/action_item_refresh_policy.py::carry': _writer(
        NOT_LIVE,
        "A pure planner with no I/O. 'deleted' is a field of the task rows that it compares, never of a conversation row.",
    ),
    'backend/database/action_item_refresh_policy.py::plan': _writer(
        NOT_LIVE,
        "A pure planner with no I/O. It returns receipt, create and patch dicts for action-item task rows, never conversation rows. 'status' is a task field (action_item_refresh_policy.py:103)",
    ),
    'backend/database/apps.py::change_app_approval_status': _writer(
        NOT_LIVE,
        "Updates the `apps` collection doc (apps.py:337-339). 'status' is the app approval state",
    ),
    'backend/database/batch_pipeline_intake.py::admit': _writer(
        NOT_LIVE,
        "Admission patches conversations.record_lane_owner for record-origin uploads (batch_pipeline_intake.py:222-236), but that field is outside the socket's watched epoch fields; intake silence otherwise settles a staged result through batch-pipeline collections into ordered merge",
    ),
    'backend/database/batch_pipeline_coalescing.py::enqueue': _writer(
        NOT_LIVE,
        "Tx.put targets the batch-pipeline store collections (coalesce_*, intakes, content) at batch_pipeline_coalescing.py:106-128. 'status' sits on the content receipt",
    ),
    'backend/database/batch_pipeline_coalescing_completion.py::write': _writer(
        NOT_LIVE,
        'Updates intake and users/{uid}/sync_content_ledger docs (batch_pipeline_coalescing_completion.py:73-76; ref at sync_ledger.py:104-106)',
    ),
    'backend/database/card_list_review.py::resume': _writer(
        NOT_LIVE,
        "Retries only the v3_list_review bit on existing recordings or cards. No session or listen content changes.",
    ),
    'backend/database/card_list_review.py::stage': _writer(
        NOT_LIVE,
        "Combines list admission with recording cut or send-block patches. No listen content or session fields change.",
    ),
    'backend/database/card_list_review.py::mark': _writer(
        NOT_LIVE,
        "Reads deleted as a membership filter. Its only conversation write sets v3_list_review on an existing row, preserving every listen field.",
    ),
    'backend/database/candidates.py::_task_create_storage': _writer(
        NOT_LIVE,
        "A pure builder of a task document dict. 'status' is TaskStatus (candidates.py:859)",
    ),
    'backend/database/candidates.py::_task_update_storage': _writer(
        NOT_LIVE,
        "A pure builder of a task patch dict. 'status' is a task status (candidates.py:892-901)",
    ),
    'backend/database/candidates.py::claim_candidate_for_legacy_promotion': _writer(
        NOT_LIVE,
        'Writes only the candidate and resolution-claim docs (candidates.py:1295, 1305; refs at 135, 159)',
    ),
    'backend/database/candidates.py::reconcile_migrated_candidate': _writer(
        NOT_LIVE,
        'Writes only the candidate and claim docs (candidates.py:1239, 1241)',
    ),
    'backend/database/candidates.py::resolve_candidate_without_mutation': _writer(
        NOT_LIVE,
        'Writes only the candidate doc (candidates.py:1161)',
    ),
    'backend/database/candidates.py::resolve_task_candidate': _writer(
        NOT_LIVE,
        "The conversation row gets only {'structured': ...} via linked_patch (candidates.py:972, 1057; summary_task_links.py:47). 'status' writes go to task, candidate and outbox docs (1085-1087)",
    ),
    'backend/database/capture_end.py::store': _writer(
        NOT_LIVE,
        'Updates users/{uid}/recording_sessions/{id}.capture_end only (capture_end.py:37-42, 82)',
    ),
    'backend/database/cloud_admission_grace.py::stamp': _writer(
        NOT_LIVE,
        'Writes only the user grace field and a Go paid release job via go_paid_release.owe.',
    ),
    'backend/database/conversation_finalization_jobs.py::_abandon_byok_finalization_job_txn': _writer(
        NOT_LIVE,
        "The row write needs status=='processing' and not deferred (conversation_finalization_jobs.py:3590) before update at 3649",
    ),
    'backend/database/conversation_finalization_jobs.py::_claim_finalization_job_txn': _writer(
        NOT_LIVE,
        'Updates only the finalization job doc (conversation_finalization_jobs.py:1026)',
    ),
    'backend/database/conversation_finalization_jobs.py::_claim_finalization_replay_txn': _writer(
        NOT_LIVE,
        "Job-doc writes only. Its sole row write goes through _dead_letter_finalization_job, which fences status=='processing' (conversation_finalization_jobs.py:1931)",
    ),
    'backend/database/conversation_finalization_jobs.py::_complete_server_batch_capture_txn': _writer(
        NOT_LIVE,
        "Fences on current.status != 'processing', returning fenced (conversation_finalization_jobs.py:1200) before the row write at 1227",
    ),
    'backend/database/conversation_finalization_jobs.py::_create_or_get_finalization_intent_txn': _writer(
        BUMP,
        "Sets the row's status='processing' plus finalization_job_id (conversation_finalization_jobs.py:740-745, 828-835) via _apply_snapshot_bound_projection:577. No in_progress fence (End/finalize/recovery on a live row)",
        'backend/database/conversation_finalization_jobs.py::create_or_get_finalization_intent',
    ),
    'backend/database/conversation_finalization_jobs.py::_dead_letter_finalization_job': _writer(
        NOT_LIVE,
        "The row update is gated on conversation.status=='processing' (conversation_finalization_jobs.py:1931). Write at 1967",
    ),
    'backend/database/conversation_finalization_jobs.py::_defer_sync_revision_fence_txn': _writer(
        NOT_LIVE,
        "The row is only read (status!='processing' check at conversation_finalization_jobs.py:1321). Only job_ref is updated (1334)",
    ),
    'backend/database/conversation_finalization_jobs.py::_grant_finalization_budget_requeue_txn': _writer(
        NOT_LIVE,
        'Updates only the job doc (conversation_finalization_jobs.py:1807)',
    ),
    'backend/database/conversation_finalization_jobs.py::_mark_finalization_completed_txn': _writer(
        NOT_LIVE,
        'Updates only the job doc (conversation_finalization_jobs.py:1100)',
    ),
    'backend/database/conversation_finalization_jobs.py::_mark_finalization_fenced_txn': _writer(
        NOT_LIVE,
        "The privacy terminal requires status=='processing' and the current job ID and revision before updating the row",
    ),
    'backend/database/conversation_finalization_jobs.py::_mark_finalization_retryable_txn': _writer(
        NOT_LIVE,
        'Updates only the job doc (conversation_finalization_jobs.py:1709)',
    ),
    'backend/database/conversation_finalization_jobs.py::_reacquire_deferred_processing_txn': _writer(
        NOT_LIVE,
        'Requires status in {processing, completed} and deferred is True (conversation_finalization_jobs.py:3347-3353) before update at 3356',
    ),
    'backend/database/conversation_finalization_jobs.py::_record_meeting_receipt_txn': _writer(
        NOT_LIVE,
        "Writes finalization_job_id with no in-txn status fence. Its only caller requires status=='completed' and not deferred (utils/conversations/meeting_receipt.py:48), so the row is a finalized desktop meeting",
    ),
    'backend/database/conversation_finalization_jobs.py::_resume_blocked_byok_job_txn': _writer(
        NOT_LIVE,
        'Updates only the job doc (conversation_finalization_jobs.py:929)',
    ),
    'backend/database/conversation_merge_jobs.py::admit': _writer(
        NOT_LIVE,
        "All sources must have status=='completed' (conversation_merge_jobs.py:58) before setting status='merging'",
    ),
    'backend/database/conversation_merge_jobs.py::TargetClaim.mark': _writer(
        NOT_LIVE,
        'The transaction marks only a processing or completed target owned by this merge, with no listen session.',
    ),
    'backend/database/conversation_merge_jobs.py::finish_recovery': _writer(
        NOT_LIVE,
        "Writes only sources with status=='merging' and a matching merge_job_id (conversation_merge_jobs.py:281)",
    ),
    'backend/database/conversation_mutations.py::apply_conversation_sync_mutation': _writer(
        NOT_LIVE,
        "The patch is only structured.title, user_title, summary_due_at and starred (conversation_mutations.py:85, 103, 219). 'status' appears only in the receipt response (213)",
    ),
    'backend/database/conversation_parked_status.py::settle_in_transaction': _writer(
        NOT_LIVE,
        "Classify() needs status=='processing' (conversation_parked_status.py:55) before update to completed at 206",
    ),
    'backend/database/conversation_processing_recovery.py::_complete_orphan_conversation_txn': _writer(
        NOT_LIVE,
        "Requires status=='processing' (conversation_processing_recovery.py:170)",
    ),
    'backend/database/conversation_processing_recovery.py::_complete_unstampable_orphan_conversation_txn': _writer(
        NOT_LIVE,
        "Requires status=='processing' (conversation_processing_recovery.py:92)",
    ),
    'backend/database/conversation_quiet_checks.py::_evaluate_quiet_check': _writer(
        BUMP,
        "Sets server_batch_audio_closed=True and listen_batch_producer.phase='ended' (conversation_quiet_checks.py:300-303) on an in_progress row whose lease or grace expired. A reconnecting socket must see this",
    ),
    'backend/database/conversation_quiet_checks.py::arm_quiet_check': _writer(
        NOT_LIVE,
        "The row patch is only listen_quiet_timeout_seconds and listen_finalization_requires_byok (conversation_quiet_checks.py:115-120, 137-142). 'status' is a read (92) or the job doc. Called by the socket itself",
    ),
    'backend/database/conversation_terminal_title.py::recover_deferred_processing_failure_txn': _writer(
        NOT_LIVE,
        'Requires status in {processing, completed} (conversation_terminal_title.py:483)',
    ),
    'backend/database/conversation_tombstones.py::hide_row': _writer(
        BUMP,
        'Sets deleted=True (and status=completed if processing) on any row with no in_progress fence, inside the accept_deletion or record_deletion transaction',
        (
            'backend/database/conversation_tombstones.py::accept_deletion',
            'backend/database/conversation_tombstones.py::record_deletion',
        ),
    ),
    'backend/database/conversations.py::claim_conversation_status': _writer(
        BUMP,
        'CAS on expected_status, which can be in_progress (e.g. in_progress->processing), and can also move processing->in_progress (conversations.py:4238). Write at 4245',
    ),
    'backend/database/conversations.py::claim_conversation_status_in_txn': _writer(
        BUMP,
        'A pure patch builder with no write itself. Commit owners whose expected_status can be in_progress: 4226 and 2151 (expected_status=existing.status). Callers at conversation_finalization_jobs.py:1629 (processing fence 1627) and conversations_v3_fence.py:77 (v3_derived) are not live',
        (
            'backend/database/conversations.py::claim_conversation_status',
            'backend/database/conversations.py::persist_processing_result_with_lifecycle',
        ),
    ),
    'backend/database/conversations.py::delete_conversation': _writer(
        BUMP,
        'Hard-deletes the row with no status check (conversations.py:3689)',
    ),
    'backend/database/merged_sources.py::_claim_one': _writer(
        NOT_LIVE,
        "Writes a source's deletion mark and its later erasures, never a conversation row. 'deleted' is a default for a row it reads.",
    ),
    'backend/database/go_conversation_purge.py::delete_document': _writer(
        BUMP,
        'Commits the hard delete alongside the Go purge notice under the caller’s user-delete epoch.',
        'backend/database/conversations.py::delete_conversation',
    ),
    'backend/database/conversations.py::delete_pipeline_ledger_row': _writer(
        NOT_LIVE,
        'Deletes users/{uid}/pipeline_ledger/{cid}, not the conversation (conversations.py:3667)',
    ),
    'backend/database/conversations.py::get_public_shared_conversation_bounded': _writer(
        NOT_LIVE,
        'A read path. The dict is a response (conversations.py:2547-2550)',
    ),
    'backend/database/conversations.py::persist_processing_result_with_lifecycle': _writer(
        BUMP,
        'Merges processor output (status/discarded/finalization_status) with no in-txn status fence. The CAS uses expected_status=existing.status (conversations.py:2151-2160); writes at 2196-2201',
    ),
    'backend/database/conversations.py::promote_final_pass_if_current': _writer(
        NOT_LIVE,
        "Refuses unless status=='completed' (conversations.py:6094). 'status' is also inside speaker_resolution",
    ),
    'backend/database/conversations.py::restore_conversation_from_discarded': _writer(
        BUMP,
        'Clears discarded and sets sync_relevance_user_kept with no status fence (conversations.py:4370, 4390). Only flag clearing, so low value, but it changes a closed flag',
    ),
    'backend/database/conversations.py::rule_discard_outcome': _writer(
        NOT_LIVE,
        "Refuses unless status=='completed' (conversations.py:4300)",
    ),
    'backend/database/conversations.py::set_conversation_as_discarded': _writer(
        BUMP,
        'Direct update discarded=True with no status check (conversations.py:4262). Called by lifecycle.discard (utils/conversations/lifecycle.py:699)',
    ),
    'backend/database/conversations.py::transition_conversation_status': _writer(
        BUMP,
        'Unconditional status update (conversations.py:4088). No production caller in database/utils/routers/services, only tests and scripts',
    ),
    'backend/database/conversations_v3.py::claim_audio_purge': _writer(
        NOT_LIVE,
        "Refuses unless status=='completed' (conversations_v3.py:3024). Donors get only custody-field clears (2971-2983)",
    ),
    'backend/database/conversations_v3.py::commit_projection': _writer(
        NOT_LIVE,
        "Watched keys are written only on v3_derived rows (set 2155, absorb deleted/discarded 2161, delete 2181). Source recordings, the socket's row, get only claims/v3_pending/purge fields (2230, 2278)",
    ),
    'backend/database/conversations_v3_backfill_runs.py::create_run': _writer(
        NOT_LIVE,
        "Creates a backfill run doc with status 'planned' (conversations_v3_backfill_runs.py:47)",
    ),
    'backend/database/conversations_v3_backfill_runs.py::update_run': _writer(
        NOT_LIVE,
        '(1) writes the backfill run doc users/{uid}/conversations_v3_backfill_runs/{run_id} (conversations_v3_backfill_runs.py:23,33), not a conversation row; tx.update at :100',
    ),
    'backend/database/conversations_v3_processing.py::begin_processing': _writer(
        BUMP,
        "Sets 'status':'processing' (:1106, tx.update :1112) or failure_patch status completed (:1096). Txn never checks current status (:1076), so an in_progress row is not excluded",
    ),
    'backend/database/conversations_v3_processing.py::settle_processing': _writer(
        NOT_LIVE,
        "Sets 'status':'completed' only for a skipped pass that names its content, on a discarded row (settle_deleted_text). That row is a card that stands on recordings, never the socket's row",
    ),
    'backend/database/conversations_v3_processing.py::store_summary': _writer(
        BUMP,
        "Open_lock sets 'status':'completed' (:276) when v3_unlocked (:273,:282). Non-live path allows status in_progress (:287 settled check). Live path writes only LIVE_SUMMARY_FIELD (:261)",
    ),
    'backend/database/conversations_v3_rederive.py::load_live_rederive': _writer(
        NOT_LIVE,
        "(4) pure read: queries rows. The 'status' dict at :279 is an in-memory 'existing' projection that is returned and never written",
    ),
    'backend/database/conversations_v3_rederive.py::undo_live_rederive': _writer(
        BUMP,
        'Sets deleted/discarded on created rows (:592) and tx.set restores full prior rows (:601). No status fence, so a row could be in_progress. One txn covers SEVERAL cids (ids)',
    ),
    'backend/database/frame_requests.py::attach_frame_request_to_conversation': _writer(
        NOT_LIVE,
        "(2) conversation row gets only has_content/has_photos (frame_requests.py:343). 'discarded' at :336 is in the photo subdoc payload",
    ),
    'backend/database/frame_requests.py::delete_frame_requests_for_conversation': _writer(
        NOT_LIVE,
        '(1) deletes frame_requests rows and conversation_keyframe_jobs/{cid} (frame_requests.py:1196); conversation row untouched',
    ),
    'backend/database/from_segments_chunks.py::purge_chunks': _writer(
        NOT_LIVE,
        '(1) batch-deletes users/{uid}/from_segments_chunks/{cid}-NNN (from_segments_chunks.py:12-16)',
    ),
    'backend/database/goals.py::_new_goal_payload': _writer(
        NOT_LIVE,
        '(1)/(4) builds a goal document payload (goals.py:485,493); no conversation write',
    ),
    'backend/database/goals.py::normalize_goal_storage': _writer(
        NOT_LIVE,
        '(4) pure projection of a goal dict (goals.py:358); no write',
    ),
    'backend/database/import_jobs.py::cancel_import_job_if_active': _writer(
        NOT_LIVE,
        '(1) import_jobs/{job_id} doc (import_jobs.py:51,59)',
    ),
    'backend/database/import_jobs.py::claim_import_job_for_processing': _writer(
        NOT_LIVE,
        '(1) import_jobs/{job_id} doc, never conversations (import_jobs.py)',
    ),
    'backend/database/import_jobs.py::reap_stale_import_job_if_stale': _writer(
        NOT_LIVE,
        '(1) import_jobs/{job_id} doc, never conversations (import_jobs.py)',
    ),
    'backend/database/listen_batch_reconnect.py::answer_handover': _writer(
        BUMP,
        "Holder answers a connection that asked for its recording: writes listen_batch_producer.handover on its own open row; the token, phase and lease stay",
    ),
    'backend/database/listen_batch_reconnect.py::claim': _writer(
        BUMP,
        'Takeover: writes a new listen_batch_producer token/phase active/boundary_at on an open in_progress row (listen_batch_reconnect.py:105-119; _open :27-33)',
    ),
    'backend/database/listen_batch_reconnect.py::disconnect': _writer(
        BUMP,
        "Changes listen_batch_producer.phase to disconnected/ended and deadline (:172,:183) on an open in_progress row. Producer's own drain, but the phase is watched",
    ),
    'backend/database/listen_batch_reconnect.py::end_disabled_hold': _writer(
        BUMP,
        "Another socket moves a drained hold's phase to 'ended' (:209) on an open in_progress row (:207)",
    ),
    'backend/database/listen_batch_reconnect.py::renew': _writer(
        NOT_LIVE,
        '(3) own token only (:135); extends only listen_batch_producer.lease_expires_at (:138)',
    ),
    'backend/database/mcp_oauth.py::revoke_grant': _writer(
        NOT_LIVE,
        '(1) mcp_oauth_grants plus access/refresh token docs (mcp_oauth.py:1254-1260)',
    ),
    'backend/database/memory_apply_store.py::_reactivate_replacement_lineage_item': _writer(
        NOT_LIVE,
        '(1) MemoryItem payload, status active (memory_apply_store.py:1322); a memory item, not a conversation',
    ),
    'backend/database/memory_apply_store.py::_write_canonical_review_resolution': _writer(
        NOT_LIVE,
        '(1) memory_review_queue doc (:796,:816) and memory_corrections',
    ),
    'backend/database/messaging.py::MessagingStore._claim': _writer(
        NOT_LIVE,
        '(1) channel inbox docs: ref=self.db.document(path) (messaging.py:402), status query on ref.parent (:409), updates :442,:448',
    ),
    'backend/database/messaging.py::MessagingStore.claim_expired': _writer(
        NOT_LIVE,
        "(1) collection_group('inbox') rows (messaging.py:684,698)",
    ),
    'backend/database/messaging.py::MessagingStore.complete': _writer(
        NOT_LIVE,
        '(1) inbox doc path, status done (messaging.py:468)',
    ),
    'backend/database/messaging.py::MessagingStore.enqueue': _writer(
        NOT_LIVE,
        '(1) channel_identities/{id}/inbox doc (messaging.py:331)',
    ),
    'backend/database/messaging.py::MessagingStore.retry': _writer(
        NOT_LIVE,
        '(1) inbox doc path, status pending (messaging.py:712)',
    ),
    'backend/database/no_speech_terminal.py::_close_txn': _writer(
        BUMP,
        'In_progress row (fenced status==in_progress :71) gets status completed and discarded True (:104-109). Txn fn; the only runner is close_no_speech',
        'backend/database/no_speech_terminal.py::close_no_speech',
    ),
    'backend/database/open_loops.py::upsert_loop': _writer(
        NOT_LIVE,
        '(1) users/{uid}/open_loops/{loop_id} (open_loops.py:41,94)',
    ),
    'backend/database/oversized_conversation_terminal.py::_complete_oversized_in_progress_conversation_txn': _writer(
        BUMP,
        'In_progress row (:89) gets status completed (:124,:129). Txn fn; the only runner is complete_oversized_in_progress_conversation',
        'backend/database/oversized_conversation_terminal.py::complete_oversized_in_progress_conversation',
    ),
    'backend/database/owner_identity_availability.py::observe': _writer(
        NOT_LIVE,
        "(2) fenced status=='completed' in txn (owner_identity_availability.py:51); writes only FIELD digest (:66)",
    ),
    'backend/database/proactivity.py::publish_item': _writer(
        NOT_LIVE,
        '(1) proactivity item doc (proactivity.py:45,242). Status/deleted dict at :222 is a read guard on source',
    ),
    'backend/database/quiet_check_retirement.py::restore_quiet_check_in_transaction': _writer(
        NOT_LIVE,
        '(1) updates the conversation_finalization_jobs quiet doc (quiet_check_retirement.py:65,70). Conversation status written by its caller claim_conversation_status (conversations.py:4239)',
    ),
    'backend/database/record_wal_merge.py::publication': _writer(
        NOT_LIVE,
        "(2) deleted patch (:88) only applies to merge sources fenced status=='merging' (review_overlay_merge.py:73); without a merge job, expected={} (:44); donors fenced deleted (:80)",
    ),
    'backend/database/mobile_late_marker.py::mark_pending': _writer(
        NOT_LIVE,
        'Updates only recording_sessions/{sid}.mobile_late_upload after an expired lease. No conversation write.',
    ),
    'backend/database/recording_sessions.py::_create_or_get_recording_session_txn': _writer(
        NOT_LIVE,
        "Marks 'deleted' only on its local copy of the row, for the answer to a reconnect. The transaction writes the session row and external_data, never 'deleted'",
    ),
    'backend/database/recording_sessions.py::tombstone_and_delete_empty_conversation': _writer(
        BUMP,
        'Deletes an empty in_progress row (fenced status in_progress/processing :313; transaction.delete :375)',
    ),
    'backend/database/redis_db.py::release_conversation_goal_lock': _writer(
        NOT_LIVE,
        '(1) Redis key conv_goal_lock (redis_db.py:1634)',
    ),
    'backend/database/redis_db.py::remove_conversation_to_uid': _writer(
        NOT_LIVE,
        '(1) Redis memories-visibility/public-memories (redis_db.py:561-562)',
    ),
    'backend/database/redis_db.py::set_migration_status': _writer(
        NOT_LIVE,
        '(1) Redis migration_status:{uid} (redis_db.py:915)',
    ),
    'backend/database/review_queue.py::_advance_legacy_scan_cursor': _writer(
        NOT_LIVE,
        'Sets or removes only the legacy review pagination cursor.',
    ),
    'backend/database/review_queue.py::expire_review_conflicts': _writer(
        NOT_LIVE,
        'Expires memory review queue entries only.',
    ),
    'backend/database/review_queue.py::resolve_review_conflict': _writer(
        NOT_LIVE,
        'Updates the resolution on the memory review queue document.',
    ),
    'backend/database/review_store.py::enqueue_review_proposal': _writer(
        NOT_LIVE,
        'Stores the proposal under the review_proposals collection.',
    ),
    'backend/database/review_store.py::finish_answer': _writer(
        NOT_LIVE,
        'Updates review answers, attention budget and proposal status only.',
    ),
    'backend/database/review_memory_hygiene.py::record_change': _writer(
        NOT_LIVE,
        '(1) memory_items/review_changes docs (review_memory_hygiene.py:144,274,310,328)',
    ),
    'backend/database/review_memory_hygiene.py::set_undone': _writer(
        NOT_LIVE,
        '(1) memory_items/review_changes docs (review_memory_hygiene.py:335,361,401,408)',
    ),
    'backend/database/server_batch_audio.py::close_missing_window': _writer(
        BUMP,
        'Sets the watched closed flag server_batch_audio_closed when finalization stops waiting for the first live window; the producer socket can still hold the row',
    ),
    'backend/database/server_batch_audio.py::close_server_batch_audio': _writer(
        BUMP,
        'Sets the watched closed flag server_batch_audio_closed (:88) on a live row (:83). Callers are listen paths (routers/listen/conversations.py:1398, batch_close.py:45), but other sockets can hold the row',
    ),
    'backend/database/short_term_memories.py::mark_consolidated': _writer(
        NOT_LIVE,
        '(1) users/{uid}/short_term docs (short_term_memories.py:13,30)',
    ),
    'backend/database/short_term_memories.py::tombstone_source': _writer(
        NOT_LIVE,
        '(1) users/{uid}/short_term docs (short_term_memories.py:76)',
    ),
    'backend/database/speaker_assignment_effects.py::persist_assignment_effects': _writer(
        NOT_LIVE,
        "(2) 'discarded' (speaker_assignment_effects.py:190) only read into a learning job payload; writes go to people/user/jobs docs (:204-222)",
    ),
    'backend/database/speaker_auto_enroll.py::retract_conversation': _writer(
        BUMP,
        'Sets deleted True on the conversation row (speaker_auto_enroll.py:304) with no status fence. Called from the delete path (conversations.py:3679), so the row can be live',
    ),
    'backend/database/stuck_backfill.py::_close_txn': _writer(
        BUMP,
        'Status completed and discarded True (stuck_backfill.py:108-113) on a stuck row with no status fence beyond _fences (:47-83); likely in_progress. Txn fn; the only runner is close_noise',
        'backend/database/stuck_backfill.py::close_noise',
    ),
    'backend/database/sync_jobs.py::create_sync_job': _writer(
        NOT_LIVE,
        '(1) Redis job JSON (sync_jobs.py:253)',
    ),
    'backend/database/shopify_prepaid_grants.py::claim_grant': _writer(
        NOT_LIVE,
        '(1) writes the shopify_prepaid_grants doc and users/{uid}.subscription_promo',
    ),
    'backend/database/shopify_prepaid_grants.py::revoke_grant': _writer(
        NOT_LIVE,
        '(1) writes the shopify_prepaid_grants doc and users/{uid}.subscription_promo',
    ),
    'backend/database/users.py::ensure_backend_onboarding_admission': _writer(
        NOT_LIVE,
        '(1) users/{uid}/onboarding_admission/current (users.py:2206,2230)',
    ),
    'backend/database/users.py::set_user_training_data_opt_in': _writer(
        NOT_LIVE,
        '(1) the users/{uid} doc (users.py:2527-2528)',
    ),
    'backend/database/vector_db.py::upsert_memory_vectors_batch': _writer(
        NOT_LIVE,
        "The 'status' key is Pinecone metadata in a batch upsert (vector_db.py:547). No conversation row is written.",
    ),
    'backend/routers/action_items.py::_batch_mutation_response': _writer(
        NOT_LIVE,
        'Builds an HTTP response dict (action_items.py:89). Nothing is written.',
    ),
    'backend/routers/apps.py::create_app': _writer(
        NOT_LIVE,
        'Writes the review status through add_app_to_db to plugins_data/{app_id}, never to a conversation.',
    ),
    'backend/routers/conversations.py::delete_action_item': _writer(
        NOT_LIVE,
        "Writes only structured.action_items and the edit revision (conversations.py:2588 -> database/conversations.py:4423). It also deletes action_items docs. 'status' is in the response.",
    ),
    'backend/routers/conversations.py::delete_conversation': _writer(
        BUMP,
        'Physically deletes the row (via conversations.py:2411 -> merge_conversations.py:1016 -> database/conversations.py:3689). accept_deletion or record_deletion sets deleted=True first. No status fence.',
        (
            'backend/database/conversations.py::delete_conversation',
            'backend/database/conversation_tombstones.py::record_deletion',
            'backend/database/conversation_tombstones.py::accept_deletion',
        ),
    ),
    'backend/routers/conversations.py::unlink_calendar_event': _writer(
        NOT_LIVE,
        "Writes only {'calendar_event': None} (conversations.py:1838). 'status' is in the response.",
    ),
    'backend/routers/developer.py::delete_conversation_endpoint': _writer(
        BUMP,
        'Deletes the row through delete_conversation_and_frame_evidence (developer.py:2739 -> database/conversations.py:3689). There is no in_progress fence. record_deletion hides the row with its tombstone first.',
        (
            'backend/database/conversations.py::delete_conversation',
            'backend/database/conversation_tombstones.py::record_deletion',
        ),
    ),
    'backend/routers/enrichment.py::_deliver_task': _writer(
        NOT_LIVE,
        'Its watched-key dicts are JSONResponse bodies (enrichment.py:162-202). The real work is delegated to consume and outbox.',
    ),
    'backend/routers/enrichment.py::maintain': _writer(
        NOT_LIVE,
        "'discarded' is a key in the counts/report dict (enrichment.py:229). Writes are delegated to the sweeps and ticks.",
    ),
    'backend/routers/imports.py::delete_limitless_conversations': _writer(
        NOT_LIVE,
        "A stub that only returns {'deleted_count': 0} (imports.py:421). Nothing is written.",
    ),
    'backend/routers/listen/transcripts.py::_stage_tail_rewrite': _writer(
        NOT_LIVE,
        'Deletes only a settled outbox repair marker. The source patch clears a pending timestamp on a completed conversation.',
    ),
    'backend/routers/payment.py::_change_plan': _writer(
        NOT_LIVE,
        "The 'status' dicts are Stripe data and responses. Its only conversation write is unlock_all_conversations, which sets is_locked=False (database/conversations.py:5697). It never sets a closed flag or status.",
    ),
    'backend/routers/screen_frames.py::delete_all_conversation_screenshots': _writer(
        NOT_LIVE,
        'Deletes screen_frames subcollection docs and GCS objects (screen_frames.py:384). The row gets only the frame revision counter (database/screen_frames.py:344).',
    ),
    'backend/routers/screen_frames.py::delete_conversation_screenshot': _writer(
        NOT_LIVE,
        'Deletes one screen_frames doc and its blobs (utils/screen_frames/store.py:49). The parent row is untouched.',
    ),
    'backend/routers/speaker_tag_prompts.py::restore_ignored_voice': _writer(
        NOT_LIVE,
        'The transaction writes only manual_speaker_assignments on the row (database/voice_profiles.py:449) plus the voice-profile state doc.',
    ),
    'backend/utils/batch_pipeline/backlog_release_checks.py::next_piece': _writer(
        NOT_LIVE,
        "Writes only the batch pipeline's owner row, never a conversation: FIELD is 'backlog_release' in this module, the release's progress, not the listen producer map.",
    ),
    'backend/utils/batch_pipeline/intake.py::durable_status': _writer(
        NOT_LIVE,
        'Reads intake/ledger/jobs, re-drives batch job docs (intake.py:384) and returns status dicts. No conversation row is written.',
    ),
    'backend/utils/batch_pipeline/live_projection.py::replace_record': _writer(
        NOT_LIVE,
        "A pure builder that refuses unless current status=='completed' (live_projection.py:37) and not deleted or discarded (:31-35).",
    ),
    'backend/utils/batch_pipeline/owner_cancel.py::_fence': _writer(
        NOT_LIVE,
        "Owner cancel of a queued batch upload: writes batch jobs, queues, allowance holds and the intake (owner_cancel.py:210-218). 'status' is the content-ledger doc's (:222). No conversation row is written.",
    ),
    'backend/utils/batch_pipeline/record_seal_cluster_repair.py::_run': _writer(
        NOT_LIVE,
        "Writes repair cursors and prunes custody receipts. 'deleted' is a progress-dict key (:1158). Discovery filters status=='completed' (:300).",
    ),
    'backend/utils/conversations/demand_processing.py::process_recent': _writer(
        NOT_LIVE,
        'A Redis rate key (demand_processing.py:324) and response dicts.',
    ),
    'backend/utils/conversations/historical_batch.py::stamp_batch': _writer(
        NOT_LIVE,
        'A pure in-memory row mutator with no I/O, applied to batch projection rows. It sets only historical-tier enrichment fields (processing_tier, terminal_no_derived_effects, summary_*, idle_backlog, deferred, structured title), never status, deleted, closed or the producer token',
    ),
    'backend/database/record_retry_partial.py::prepare': _writer(
        BUMP,
        'Claims a stale active producer before staging the first WAL bundle.',
    ),
    'backend/utils/conversations/lifecycle.py::_finish_registered_capture': _writer(
        BUMP,
        'Both guarded registration transactions retire an in_progress capture and publish its Home state.',
        (
            'backend/utils/batch_pipeline/record_orphan_repair.py::apply_repair',
            'backend/utils/batch_pipeline/record_retry_partial.py::commit',
        ),
    ),
    'backend/utils/conversations/media_disclosure.py::visible_cards': _writer(
        NOT_LIVE,
        "A reader. It performs no Firestore write: 'is_locked' is set on the view that it returns, and the updates are of local sets.",
    ),
    'backend/utils/conversations/paid_lock_recovery.py::PaidLockRecovery.heal': _writer(
        NOT_LIVE,
        "Writes only {'is_locked': False} (paid_lock_recovery.py:67), and only for rows already locked. It never sets a closed flag or status.",
    ),
    'backend/utils/conversations/process_conversation.py::_process_conversation_steps': _writer(
        BUMP,
        'Persists status=completed/processing and deferred/discarded (process_conversation.py:3227-3274, 2546-2550, 2589-2592). The persist only requires status in {processing, completed, failed} in its payload (lifecycle.py:265); I found no check of the stored status.',
        'backend/database/conversations.py::persist_processing_result_with_lifecycle',
    ),
    'backend/utils/conversations/smart_merge_policy.py::absorb_payloads': _writer(
        BUMP,
        'A pure builder, but its donor patch sets deleted and discarded to True (smart_merge_policy.py:617-621). Committed in a transaction that has no in_progress fence on the donor. The survivor patch has no watched keys.',
        'backend/database/smart_merge.py::absorb_conversation',
    ),
    'backend/utils/conversations/typesense_index.py::_delete_index_entry': _writer(
        NOT_LIVE,
        'Deletes a Typesense search doc, never a Firestore row.',
    ),
    'backend/utils/conversations/typesense_index.py::purge_user_conversation_index': _writer(
        NOT_LIVE,
        'A Typesense filter delete (typesense_index.py:451).',
    ),
    'backend/utils/conversations/v3/planner.py::build': _writer(
        NOT_LIVE,
        "A pure builder for v3_derived cards (:881). The socket's resume lookup excludes v3_derived rows (database/conversations.py:3966), so these are never the socket's row.",
    ),
    'backend/utils/conversations/v3/service.py::_plan_projection': _writer(
        NOT_LIVE,
        'Plans v3_derived card rows only (in-memory). The live socket never holds a v3_derived row (database/conversations.py:3966).',
    ),
    'backend/utils/conversations/v3/service.py::reconcile': _writer(
        NOT_LIVE,
        'Status, deleted and settle are written only to v3_derived cards (service.py:1665). Recording rows get only claims and v3_pending fields (conversations_v3.py:2222,2247).',
    ),
    'backend/utils/dream_canary.py::seed': _writer(
        NOT_LIVE,
        'Creates a fixed synthetic completed row for the canary owner (dream_canary.py:55-60). The deletes target review docs.',
    ),
    'backend/utils/enrichment/callback.py::enrich_conversation': _writer(
        NOT_LIVE,
        "'discarded' is stored only in the in-memory PROCESS_CONTEXT (callback.py:97,188). Rule-discard requires status=='completed' (:166). The process_conversation write is covered by persist_processing_result_with_lifecycle.",
    ),
    'backend/utils/enrichment/outbox.py::sweep': _writer(
        NOT_LIVE,
        "CAS on enrichment outbox docs (outbox.py:1203). 'discarded' is a count.",
    ),
    'backend/utils/listen_pusher_session.py::ListenPusherSession._buffer_pending_conversation_request': _writer(
        NOT_LIVE,
        'An in-memory pending-request dict (listen_pusher_session.py:288). There is no Firestore write.',
    ),
    'backend/utils/llm/goals.py::extract_and_update_goal_progress': _writer(
        NOT_LIVE,
        "Writes goal docs (goals.py:426). 'status' is in the response.",
    ),
    'backend/utils/memory/atom_keyword_index.py::build_atom_keyword_document': _writer(
        NOT_LIVE,
        'Builds a Typesense memory doc (atom_keyword_index.py:257).',
    ),
    'backend/utils/memory/canonical_memory_adapter.py::refine_canonical_memory': _writer(
        NOT_LIVE,
        'The promotion status belongs to a memory item (canonical_memory_adapter.py:3151).',
    ),
    'backend/utils/memory/canonical_memory_adapter.py::resolve_canonical_memory_review': _writer(
        NOT_LIVE,
        'A memory-item review mutation (canonical_memory_adapter.py:3246+). No conversation row.',
    ),
    'backend/utils/memory/canonical_memory_adapter.py::update_canonical_memory_content': _writer(
        NOT_LIVE,
        'The memory-item promotion status (canonical_memory_adapter.py:3064).',
    ),
    'backend/utils/memory/legacy_backfill.py::_apply_one_legacy_row': _writer(
        NOT_LIVE,
        'The canonical memory-item promotion status (legacy_backfill.py:1078).',
    ),
    'backend/utils/memory/legacy_backfill.py::_upgrade_pending_admission_candidate': _writer(
        NOT_LIVE,
        'The memory-item promotion status (legacy_backfill.py:928).',
    ),
    'backend/utils/observability/owner_recognition_diagnostics.py::observe_resolver': _writer(
        NOT_LIVE,
        "The 'status' key is in an in-memory diagnostics row (owner_recognition_diagnostics.py:281).",
    ),
    'backend/utils/open_loops/daily.py::ingest_model_loops': _writer(
        NOT_LIVE,
        "The 'status' key belongs to an open-loop store doc (daily.py:311).",
    ),
    'backend/utils/other/storage.py::delete_owner_prompt_embedding_cache': _writer(
        NOT_LIVE,
        'Deletes a GCS blob (storage.py:2000).',
    ),
    'backend/utils/record_projection_rebuild.py::run': _writer(
        NOT_LIVE,
        'Updates and deletes projection-rebuild marker docs (record_projection_rebuild.py:68,95). It rebuilds playback metadata only.',
    ),
    'backend/utils/stt/diarization_eval.py::aggregate_scorecards': _writer(
        NOT_LIVE,
        'A pure scorecard dict (diarization_eval.py:338).',
    ),
    'backend/utils/sync/assignment.py::assign_in_transaction': _writer(
        BUMP,
        'A transaction body that writes donor redirects with deleted and discarded True (assignment.py:1583-1588, applied :1764-1768). Targets can be in_progress live rows (:475,:1094).',
        'backend/database/conversations.py::assign_sync_conversation',
    ),
    'backend/utils/sync/assignment_policy.py::apply_idle_contribution': _writer(
        BUMP,
        'Sets deferred in the assignment payload. The sync assignment transaction bumps the canonical conversation epoch.',
        'backend/database/conversations.py::assign_sync_conversation',
    ),
    'backend/utils/sync/owner_cancel_legacy.py::_fence': _writer(
        NOT_LIVE,
        "Owner cancel of a held legacy sync upload: writes cap holds, the hold summary and the sync_content_ledger doc whose 'status' it sets (owner_cancel_legacy.py:120-146). No conversation row is written.",
    ),
    'backend/utils/sync/processing_hold.py::settlement_patch': _writer(
        NOT_LIVE,
        'Builds the hold and custody patch in memory. The held source and its wake are written by the caller.',
    ),
    'backend/utils/sync/legacy_segment_core.py::_reprocess_conversation_after_update': _writer(
        NOT_LIVE,
        "Duplicate of enrich_conversation. 'discarded' goes only into PROCESS_CONTEXT. Rule-discard requires status=='completed'. The process_conversation call is covered by persist_processing_result_with_lifecycle.",
    ),
    'backend/database/llm_gateway_accounting.py::record_selfheal_pilot_cost': _writer(
        NOT_LIVE,
        'Writes cost totals to the selfheal_pilot_runs ledger and its cohort-row documents, never to users/{uid}/conversations.',
    ),
    'backend/database/llm_gateway_accounting.py::halt_selfheal_pilot_cost_meter': _writer(
        NOT_LIVE,
        'Halts only the selfheal_pilot_runs ledger document; no conversation row is written.',
    ),
    'backend/services/selfheal_pilot.py::acquire_scan': _writer(
        NOT_LIVE,
        'Writes scan phase and lease state only to selfheal_pilot_runs, not to conversation rows.',
    ),
    'backend/services/selfheal_pilot.py::confirm_admission': _writer(
        NOT_LIVE,
        'Writes admission status to the selfheal_pilot_runs cohort manifest, not to a conversation row.',
    ),
    'backend/services/selfheal_pilot.py::record_result': _writer(
        NOT_LIVE,
        'Writes recovery outcome and Home readback to the selfheal_pilot_runs cohort manifest and run document.',
    ),
    'backend/services/selfheal_pilot.py::refuse_candidate': _writer(
        NOT_LIVE,
        'Writes refusal status and histogram only to the selfheal_pilot_runs cohort manifest and run document.',
    ),
    'backend/services/selfheal_pilot.py::settle_admission_refusal': _writer(
        NOT_LIVE,
        'Releases pilot budget and writes refusal status only in selfheal_pilot_runs.',
    ),
    'backend/services/selfheal_pilot.py::try_reserve_admission': _writer(
        NOT_LIVE,
        'Reserves pilot budget in selfheal_pilot_runs and the cohort manifest, not on the conversation row.',
    ),
    'backend/services/selfheal_pilot.py::write_prepared_cohort': _writer(
        NOT_LIVE,
        'Creates the immutable selfheal_pilot_runs cohort manifest and ready-state record.',
    ),
}


def _field_of(key: ast.AST | None) -> str | None:
    text: str | None = None
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        text = key.value
    elif isinstance(key, ast.JoinedStr):
        parts = []
        for part in key.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                parts.append(part.value)
            elif isinstance(part, ast.FormattedValue) and ast.unparse(part.value) in PRODUCER_FIELD_NAMES:
                parts.append('listen_batch_producer')
            else:
                parts.append('?')
        text = ''.join(parts)
    elif isinstance(key, (ast.Name, ast.Attribute)) and ast.unparse(key) in PRODUCER_FIELD_NAMES:
        text = 'listen_batch_producer'
    if text is None:
        return None
    head = text.split('.', 1)[0]
    return head if head in WATCHED_FIELDS else None


def _units(tree: ast.Module):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f'{node.name}.{item.name}', item


def _names_conversation(node: ast.AST) -> bool:
    return 'conversation' in ast.unparse(node).lower()


def _candidate(unit: ast.AST, helpers: dict[str, ast.AST]) -> bool:
    fields: set[str] = set()
    writes = False
    deletes = False
    transaction_payloads: set[str] = set()
    payload_merges: list[tuple[str, str]] = []
    for node in ast.walk(unit):
        if isinstance(node, ast.Dict):
            fields.update(f for f in map(_field_of, node.keys) if f)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            field = _field_of(node.slice)
            if field:
                fields.add(field)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in WRITE_METHODS:
                writes = True
                if node.func.attr == 'update' and len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                    transaction_payloads.add(node.args[1].id)
                if (
                    node.func.attr == 'update'
                    and isinstance(node.func.value, ast.Name)
                    and len(node.args) == 1
                    and isinstance(node.args[0], ast.Call)
                    and isinstance(node.args[0].func, ast.Name)
                ):
                    payload_merges.append((node.func.value.id, node.args[0].func.id))
            elif node.func.attr in DELETE_METHODS and _names_conversation(node):
                deletes = True
    if deletes or (writes and fields):
        return True
    for payload, helper_name in payload_merges:
        helper = helpers.get(helper_name)
        if payload in transaction_payloads and helper is not None:
            for node in ast.walk(helper):
                if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
                    if any(map(_field_of, node.value.keys)):
                        return True
    return False


def _calls_bump(unit: ast.AST) -> bool:
    for node in ast.walk(unit):
        if isinstance(node, ast.Call):
            target = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', None)
            if target in BUMP_HELPERS:
                return True
    return False


def candidates(source: str, relative_path: str) -> dict[str, ast.AST]:
    if relative_path == EPOCH_MODULE or not any(marker in source for marker in CONVERSATION_MODULE_MARKERS):
        return {}
    return _tree_candidates(ast.parse(source, filename=relative_path), source, relative_path)


def _tree_candidates(tree: ast.Module, source: str, relative_path: str) -> dict[str, ast.AST]:
    lines = source.splitlines()
    helpers: dict[str, ast.AST] = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    found = {}
    for name, unit in _units(tree):
        start = min([unit.lineno, *(decorator.lineno for decorator in unit.decorator_list)])
        if WRITE_CALL.search('\n'.join(lines[start - 1 : unit.end_lineno])) and _candidate(unit, helpers):
            found[f'{relative_path}::{name}'] = unit
    return found


def all_units(paths: list[Path]) -> dict[str, ast.AST]:
    units: dict[str, ast.AST] = {}
    for path in paths:
        relative = path.relative_to(REPO_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=relative)
        units.update({f'{relative}::{name}': unit for name, unit in _units(tree)})
    return units


def violations(found: dict[str, ast.AST], units: dict[str, ast.AST], inventory: dict[str, Writer]) -> list[str]:
    errors = []
    for key in sorted(found):
        writer = inventory.get(key)
        if writer is None:
            errors.append(f'{key}: unclassified conversation writer; add it to INVENTORY as bump or not_live')
    for key, writer in sorted(inventory.items()):
        if key not in found:
            errors.append(f'{key}: stale INVENTORY entry; the writer moved or no longer matches')
            continue
        if writer.kind not in {BUMP, NOT_LIVE} or not writer.reason.strip():
            errors.append(f'{key}: entry needs kind bump|not_live and a reason')
            continue
        if writer.kind == BUMP:
            for owner in writer.owners(key):
                if owner not in units:
                    errors.append(f'{key}: bump owner {owner} does not exist')
                elif not _calls_bump(units[owner]):
                    errors.append(f'{key}: bump owner {owner} does not call bump_conversation_epoch(s)')
    return errors


def source_files() -> list[Path]:
    files: list[Path] = [REPO_ROOT / 'backend/scripts/repair_live_archive.py']
    for root in SOURCE_ROOTS:
        files.extend((REPO_ROOT / root).rglob('*.py'))
    return sorted(path for path in files if '__pycache__' not in path.parts)


def scan() -> tuple[dict[str, ast.AST], dict[str, ast.AST]]:
    """Parse each source file once, and only a file that can hold a candidate (a
    conversation marker and a write call) or a bump owner (a bump helper's name)."""
    found: dict[str, ast.AST] = {}
    units: dict[str, ast.AST] = {}
    for path in source_files():
        relative = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding='utf-8')
        if not any(marker in source for marker in CONVERSATION_MODULE_MARKERS):
            continue
        if not WRITE_CALL.search(source) and not any(helper in source for helper in BUMP_HELPERS):
            continue
        tree = ast.parse(source, filename=relative)
        units.update({f'{relative}::{name}': unit for name, unit in _units(tree)})
        if relative != EPOCH_MODULE:
            found.update(_tree_candidates(tree, source, relative))
    return found, units


def main() -> int:
    found, units = scan()
    errors = violations(found, units, INVENTORY)
    if errors:
        print('Listen epoch writer inventory failed:', file=sys.stderr)
        print('\n'.join(errors), file=sys.stderr)
        return 1
    print(f'Listen epoch writer inventory passed ({len(found)} writers).')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
