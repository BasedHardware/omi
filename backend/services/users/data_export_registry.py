"""Every collection under ``users/{uid}``, and whether the data export includes it.

A path is the collection names below the user document, without document ids. Add a new collection here when you
add its writer: ``tests/unit/test_data_export_registry.py`` fails until it is declared, and an export lists an
undeclared collection it meets in ``export_manifest`` without its contents. When unsure, do not export: the file
must never carry a token, a key or another person's data.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Collection, Iterator, Mapping, Optional

from config import deleted_time
from database.open_loops import reveal as reveal_open_loop
from database.review_store import decode_doc
from utils import encryption
from utils.other.portability_read import verified_encrypted_read

logger = logging.getLogger(__name__)

Row = dict[str, Any]


@dataclass(frozen=True)
class Export:
    # Where the rows go in the file. 'reader' collections have their own decrypting/filtering reader in
    # data_export.py; 'other_data' is one array per collection; nested ones default to 'nested_records'.
    section: str = 'other_data'
    key: str = ''
    decode: Optional[Callable[[str, Row], Row]] = None
    drop: tuple[str, ...] = ()
    # Set when rows repeat what was said. 'row': judge the whole row. 'id': the row is stored under its
    # conversation's id. Any other value names the list field whose items are judged one by one.
    speech: str = ''
    # What happens to a row when the user deletes the conversation behind it, following the app. 'out': the row goes
    # too. 'memory': so does the row of a memory, with every row that repeats that memory. 'unlink': the app still
    # shows the row, so only the link and its quote go. 'prove': the row stays only while everything it cites is in
    # the file. Unset: nothing to judge beyond ``speech``.
    deleted: str = ''


# Undo snapshots of a transcript, as storage bytes. The transcript has its own place in the file, and a
# correction's own before and after text stays in the row.
_TRANSCRIPT_COPIES = ('transcript_segments', 'manual_speaker_assignments', 'transcript_correction_overlay')


def _revealed(uid: str, value: Any) -> Any:
    """Review content with every encrypted value opened: an edit journal nests stored fields inside its own."""
    if isinstance(value, dict):
        if set(value) == {'review_encrypted_v1'}:
            return _revealed(uid, (decode_doc(uid, {'summary': value}) or {})['summary'])
        return {k: _revealed(uid, v) for k, v in value.items() if k not in _TRANSCRIPT_COPIES}
    return [_revealed(uid, item) for item in value] if isinstance(value, list) else value


def _review(uid: str, row: Row) -> Row:
    return _revealed(uid, row)


def _loop(uid: str, row: Row) -> Row:
    decoded = dict(row)
    if 'data' in decoded:
        # A loop's evidence and title are replaced by updates that may name no conversation, so the
        # conversations it lists do not vouch for them.
        loop = {
            k: v for k, v in reveal_open_loop(decoded['data'], uid).items() if k not in ('evidence', 'source_title')
        }
        loop['history'] = [{k: v for k, v in e.items() if k != 'evidence'} for e in loop.get('history') or ()]
        decoded['data'] = loop
        decoded.pop('data_compressed', None)
    return decoded


def _proactivity(uid: str, row: Row) -> Row:
    content = row.get('content')
    if isinstance(content, str) and content:
        return {**row, 'content': json.loads(encryption.decrypt(content, uid))}
    return row


# The product readers tolerate a failed decrypt by returning the ciphertext. An export must not.
def _decrypted(uid: str, value: Any) -> Any:
    if not isinstance(value, str):
        return value
    return verified_encrypted_read(value, encryption.decrypt(value, uid))


def _phone_number(uid: str, row: Row) -> Row:
    if row.get('data_protection_level') == 'enhanced' and 'phone_number' in row:
        return {**row, 'phone_number': _decrypted(uid, row['phone_number'])}
    return row


def _chat_file(uid: str, row: Row) -> Row:
    if row.get('document_text'):
        row = {**row, 'document_text': _decrypted(uid, row['document_text'])}
    video = row.get('video')
    if isinstance(video, dict) and video.get('transcript'):
        return {**row, 'video': {**video, 'transcript': _decrypted(uid, video['transcript'])}}
    return row


# Screen-use statistics a daily summary computes from screen captures.
_SCREEN_STATS = (
    'watching_minutes',
    'watching_minutes_unit',
    'watching_minutes_basis',
    'watching_coverage',
    'watching_by_hour',
    'reported_device_watching_minutes',
)


def _daily_summary(uid: str, row: Row) -> Row:
    stats = row.get('stats')
    if not isinstance(stats, dict):
        return row
    return {**row, 'stats': {key: value for key, value in stats.items() if key not in _SCREEN_STATS}}


def decode_row(uid: str, entry: Export, row: Mapping[str, Any]) -> Row:
    """One stored document as the user's data: decrypted, without the fields declared as dropped."""
    result = dict(row)
    if entry.decode is not None:
        try:
            result = entry.decode(uid, result)
        except Exception as exc:  # one damaged row must not deny the whole export
            logger.error('data_export_row_undecodable uid=%s error=%s', uid, type(exc).__name__)
            return {'id': row.get('id'), '$undecodable': True}
    for field in entry.drop:
        result.pop(field, None)
    return result


_CONVERSATION_PATH = re.compile(r'(?:conversations|transcript_corrections)/([^/#\s]+)')
_QUOTES = ('quote', 'snippet', 'evidence', 'context')
# The field that says "this is a conversation", and the field that then holds its id.
_TYPED_REFS = (('type', 'id'), ('kind', 'id'), ('source_kind', 'source_id'), ('source_type', 'source_id'))


def _conversation_refs(value: Any) -> Iterator[Any]:
    """Every conversation id a stored row names, in each form its writers use."""
    if isinstance(value, str):
        if match := _CONVERSATION_PATH.match(value):
            yield match[1]
    elif isinstance(value, Mapping):
        for marker, field in _TYPED_REFS:
            if value.get(marker) == 'conversation':
                # Neither id present yields None, which no exported conversation matches.
                yield value.get(field) or value.get('conversation_id')
        if value.get('collection') in ('conversations', 'transcript_corrections'):
            yield value.get('document_id')
        for key, item in value.items():
            if key.endswith('conversation_id') and item:
                yield item
            elif key.endswith('conversation_ids'):
                yield from item or ()
            elif key == 'conversation_refs':
                yield from (ref.get('id') for ref in item or ())
            yield from _conversation_refs(key)
            yield from _conversation_refs(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _conversation_refs(item)


def _quotes_speech(value: Any) -> bool:
    if isinstance(value, Mapping):
        return any(
            (key in _QUOTES and bool(item) and not isinstance(item, list)) or _quotes_speech(item)
            for key, item in value.items()
        )
    return isinstance(value, (list, tuple)) and any(_quotes_speech(item) for item in value)


def without_cut_speech(entry: Export, row: Row, whole: Collection[str]) -> Optional[Row]:
    """The row, unless it repeats speech from a conversation that is not whole in the file.

    ``whole`` holds the exported conversations with nothing deleted from them. A conversation the user deleted
    never appears in the export loop at all, so absence from ``whole`` is the only safe test. A quote whose
    conversation is not named cannot be tested, so it stays out.
    """

    def allowed(value: Any) -> bool:
        refs = list(_conversation_refs(value))
        return all(isinstance(ref, str) and ref in whole for ref in refs) if refs else not _quotes_speech(value)

    if not entry.speech:
        return row
    if entry.speech == 'id':
        return row if row.get('id') in whole else None
    if entry.speech == 'row':
        return row if allowed(row) else None
    items = row.get(entry.speech)
    return {**row, entry.speech: [item for item in items if allowed(item)]} if isinstance(items, list) else row


_READER = Export('reader')
_TASK = Export('task_data', deleted='unlink')
_TASK_SOURCE = Export('task_data', deleted='out')
_TASK_STATE = Export('task_data')
_REVIEW_DATA = Export('memory_review_data', deleted='out')
_LEDGER = Export('memory_ledger_data', deleted='out')
_LEDGER_STATE = Export('memory_ledger_data')
_MEMORY = Export('memory_ledger_data', deleted='memory')
_JIT = Export('jit_data')
_TOP = Export('top', deleted='out')
_OTHER = Export()
_REVIEWED = Export(decode=_review, speech='row')
_NESTED = Export('nested_records')

_SECRET = 'holds sign-in tokens, keys or one-time link proofs'
_LEASE = 'lease, claim or retry state'
_OUTBOX = 'outbox or work queue'
_RECEIPT = 'idempotency receipt or internal checkpoint'
_DERIVED = 'derived copy of data exported elsewhere'
_INTERNAL = 'internal bookkeeping'
_BILLING = 'internal usage metering and entitlement accounting'
_OTHERS = 'voice biometrics, which can describe other people'
_UNSURE = 'not yet cleared for export'
_UNSOURCED = 'left out for now, not deleted: not yet checked against the conversations you deleted'
# Screen data (captures, their text and window titles, and what is derived from them) is not in the export.
_SCREEN = _UNSURE

# Text that can come from conversations. A row does not name every conversation behind it: a detailed recap draws on
# earlier recaps, an edit keeps the page it replaced, and a follow-up is reworded in place. These collections stay out
# of the file until that can be checked. Each entry says how its rows are read.
WITHHELD: dict[str, Export] = {
    'knowledge_nodes': _OTHER,
    'knowledge_edges': _OTHER,
    'entity_pages': Export(decode=_review),
    'daily_summaries': Export(decode=_daily_summary, speech='row'),
    'wrapped': _OTHER,
    'open_loops': Export(decode=_loop, speech='row'),
    'review_proposals': _REVIEWED,
    'review_answers': _REVIEWED,
    'review_changes': _REVIEWED,
    'proactivity_items': Export(decode=_proactivity, speech='row'),
}

# Order is the order of keys inside each section of the file.
USER_COLLECTIONS: dict[str, Export | str] = {
    # Read by dedicated readers in data_export.py.
    'conversations': _READER,
    'conversations/photos': _READER,
    'messages': _READER,
    'memories': _READER,
    'people': _READER,
    'action_items': _READER,
    'frame_requests': _READER,
    # Sections the file already had.
    'frame_vision_receipts': _TOP,
    'conversation_keyframe_jobs': _TOP,
    'memory_review_queue': _REVIEW_DATA,
    'memory_corrections': _REVIEW_DATA,
    # First, because the rows after them can repeat a deleted memory without naming its conversation.
    'memory_items': _MEMORY,
    'memory_historical_overrides': _MEMORY,
    'memory_operations': _LEDGER,
    'memory_commits': _LEDGER,
    'memory_deletion_receipts': _LEDGER_STATE,
    'memory_source_replacements': _LEDGER,
    'memory_ledger_reopens': _LEDGER_STATE,
    'memory_lineage': _LEDGER_STATE,
    'memory_evidence': _LEDGER,
    'jit_trigger_feedback': _JIT,
    'jit_proactivity_events': _JIT,
    'jit_proactivity_daily_budgets': _JIT,
    'jit_proactivity_candidate_turns': _JIT,
    'candidates': _TASK,
    'goals': _TASK,
    'workstreams': _TASK,
    'staged_tasks': _TASK,
    'task_recurrence_inbox': _TASK_SOURCE,
    'task_feedback': _TASK_STATE,
    'task_outcomes': _TASK_STATE,
    'task_interventions': _TASK,
    'task_attention_overrides': _TASK_STATE,
    'task_context_snapshots': _TASK_STATE,
    'task_open_loop_snapshots': _TASK_STATE,
    'chat_first_proactive_intents': _TASK_SOURCE,
    'chat_first_dead_letters': _TASK_SOURCE,
    'chat_first_deferrals': _TASK_SOURCE,
    'goals/events': Export('task_data', 'goal_events', deleted='unlink'),
    'goals/goal_history': Export('task_data', 'goal_history'),
    'workstreams/events': Export('task_data', 'workstream_events', deleted='unlink'),
    'workstreams/artifact_refs': Export('task_data', 'workstream_artifact_refs', deleted='unlink'),
    'workstreams/continuation_checkpoints': Export(
        'task_data', 'workstream_continuation_checkpoints', deleted='unlink'
    ),
    # Model output derived from transcripts, so it is the user's data.
    'daily_memory_sweep_sources': _TASK_SOURCE,
    'daily_memory_sweep_daily_summary_staged': _TASK_SOURCE,
    'daily_memory_sweep_onboarding_staged': _TASK_SOURCE,
    'daily_memory_sweep_model_invocations': _TASK_SOURCE,
    # Everything else the user made, said, connected or can see.
    'folders': _OTHER,
    'meetings': _OTHER,
    **dict.fromkeys(WITHHELD, _UNSOURCED),
    'short_term': _DERIVED,  # retired shadow of memory_items
    'files': Export(decode=_chat_file),
    # A model-context cache, and the start of the last message, which has its own place in the file.
    'chat_sessions': Export(drop=('shaped_context', 'preview', 'preview_encrypted')),
    'x_posts': _OTHER,
    'memory_graph_assertions': Export(deleted='prove'),
    'dream_vocabulary': Export(decode=_review, speech='source', deleted='prove'),
    'open_loop_cards': _DERIVED,
    'open_loop_claims': _LEASE,
    'review_do_not_redo': _REVIEWED,
    'transcript_corrections': Export(decode=_review, speech='id'),
    'proactivity_preferences': _OTHER,
    'budget_choice': _OTHER,
    'phone_numbers': Export(decode=_phone_number),
    'channel_links': _OTHER,
    'client_devices': _OTHER,
    'hourly_usage': _OTHER,
    'desktop_daily_usage': Export(drop=('watching_seconds',)),
    'conversations/deepgram_streaming': _NESTED,
    'conversations/soniox_streaming': _NESTED,
    'conversations/speechmatics_streaming': _NESTED,
    'conversations/fal_whisperx': _NESTED,
    'conversations/prerecorded': _NESTED,
    # Left out.
    'screen_activity': _SCREEN,
    'conversations/screen_frames': _SCREEN,
    'advice': _SCREEN,
    'focus_sessions': _SCREEN,
    'integrations': _SECRET,
    'task_integrations': _SECRET,
    'fcm_tokens': _SECRET,
    'channel_link_proofs': _SECRET,
    'realtime_sessions': _SECRET,
    'api_keys': _SECRET,
    'chat_receipt_payloads': _UNSURE,
    'chat_receipts': _UNSURE,
    'chat_edit_audit': _UNSURE,
    'chat_sessions/channel_events': _UNSURE,
    'chat_sessions/channel_event_fences': _RECEIPT,
    'chat_sessions/channel_undo': _UNSURE,
    'conversations/transcript_parts': _DERIVED,
    'conversations/transcription_shadow_results': _UNSURE,
    'conversations/memory-accuracy-eval': _UNSURE,
    'conversations/analytics_markers': _INTERNAL,
    'conversations/mutation_receipts': _RECEIPT,
    'conversations/pipeline_ledger': _INTERNAL,
    'conversations/speaker_evidence': _OTHERS,
    'speaker_recurring_voices': _OTHERS,
    'speaker_tag_prompts': _OTHERS,
    'recording_speaker_decisions': _OTHERS,
    'speaker_learning_jobs': _OUTBOX,
    'deleted_conversations': 'records of deletions the user asked for',
    'deletion_times': 'records of deletions the user asked for',
    'fair_use_state': _UNSURE,
    'fair_use_events': _UNSURE,
    'lifecycle_email_sends': _UNSURE,
    'dismissed_announcements': _INTERNAL,
    'llm_usage': _BILLING,
    'chat_quota_events': _BILLING,
    'monthly_usage_totals': _BILLING,
    'go_usage_cursor': _BILLING,
    'free_allowance_months': _BILLING,
    'free_allowance_operations': _BILLING,
    'free_allowance_receipts': _BILLING,
    'ladder_v1_api_days': _BILLING,
    'llm_gateway_idempotency_claims': _RECEIPT,
    'llm_gateway_idempotency_results': _RECEIPT,
    'account_authority': _INTERNAL,
    'account_cutover': _INTERNAL,
    'account_operations': _RECEIPT,
    'agentVmMigrations': _INTERNAL,
    'audio_resend': _OUTBOX,
    'backfill_state': _INTERNAL,
    'candidate_idempotency_aliases': _RECEIPT,
    'candidate_integration_outbox': _OUTBOX,
    'candidate_pending_claims': _LEASE,
    'candidate_resolution_claims': _LEASE,
    'capture_boundary_signals': _INTERNAL,
    'capture_boundary_state': _INTERNAL,
    'capture_coverage': _INTERNAL,
    'capture_group_notes_refresh_state': _INTERNAL,
    'channel_lines': _INTERNAL,
    'channel_turn_leases': _LEASE,
    'channel_waitlist': _INTERNAL,
    'chat_first_delivery_attempts': _LEASE,
    'chat_first_e2e_harness': _INTERNAL,
    'chat_first_proactive_state': _INTERNAL,
    'client_telemetry_days': _INTERNAL,
    'conversation_recovery_state': _INTERNAL,
    'conversation_v3_end_requests': _OUTBOX,
    'conversation_v3_leases': _LEASE,
    'conversation_v3_manual_cuts': _DERIVED,
    'conversations_v3_backfill_runs': _INTERNAL,
    'conversations_v3_backfill_runs/conversations_v3_rederive_priors': _DERIVED,
    'conversations_v3_backfill_starts': _INTERNAL,
    'conversations_v3_sync_custody_repairs': _INTERNAL,
    'conversations_v3_undo_removals': _INTERNAL,
    'daily_summary_generation': _LEASE,
    'dream_runs': _INTERNAL,
    'episode_links': _DERIVED,
    'frame_deletion_outbox': _OUTBOX,
    'frame_upload_orphans': _INTERNAL,
    'from_segments_chunks': _RECEIPT,
    'home_list_index': _DERIVED,
    'list_serving_versions': _INTERNAL,
    'locked_content_recovery': _INTERNAL,
    'maintenance_state': _INTERNAL,
    'memory_control': _INTERNAL,
    'memory_outbox': _OUTBOX,
    'memory_state': _INTERNAL,
    'mobile_chunk_diagnostics': _INTERNAL,
    'people_meta': _INTERNAL,
    'pipeline_ledger': _INTERNAL,
    'port_mutations': _RECEIPT,
    'proactivity_budget_days': _INTERNAL,
    'processing_attention_items': _OUTBOX,
    'processing_backlog': _OUTBOX,
    'processing_backlog_items': _OUTBOX,
    'processing_backlog_requests': _OUTBOX,
    'processing_retry_batches': _OUTBOX,
    'processing_retry_claims': _LEASE,
    'pushd_app_integration_requests': _OUTBOX,
    'raw_live_routes': _INTERNAL,
    'recording_sessions': _INTERNAL,
    'review_attention': _INTERNAL,
    'smart_merge_audit': _INTERNAL,
    'stt_cap_fragment_claims': _LEASE,
    'stt_cap_hold_reservations': _LEASE,
    'stt_cap_hold_summary': _OUTBOX,
    'stt_cap_holds': _OUTBOX,
    'stt_cap_live_storage': _OUTBOX,
    'summary_auto_retry': _OUTBOX,
    'sync_assignment': _INTERNAL,
    'sync_content_ledger': _RECEIPT,
    'task_intelligence_control': _INTERNAL,
    'task_recommendation_decisions': _DERIVED,
    'task_recommendation_projections': _DERIVED,
    'task_snapshot_receipts': _RECEIPT,
    'work_intent_receipts': _RECEIPT,
    'workflow_mutation_receipts': _RECEIPT,
    'workstreams/artifact_heads': _DERIVED,
}

# Written into every file, because the person reading it has no other place to learn what is missing.
ABOUT = (
    'Not included for now: topics learned from your activity, connections between topics, summary pages about '
    'people and topics, yearly recaps, daily summaries, unfinished follow-ups, suggested edits, your answers to '
    'suggestions, edit history and proactive suggestions. Their text can come from your conversations, and this '
    'export does not yet check it against the ones you deleted. They have not been deleted from your account. '
    'Memories, tasks and other records made from a conversation you deleted are left out, and so is the history '
    'of deleted memories, including ones Omi replaced. Records Omi still shows are kept, without the link to a '
    'deleted conversation and quotes from it. If any conversation was deleted, chat messages come without the '
    'assistant\'s saved tool results and reasoning, which can repeat it, and without text made from them. A '
    'conversation counts as deleted here while your account keeps a record of the deletion. Chat sessions come '
    'without their preview, which is the start of the last message. A person\'s voice samples are left out '
    'together when one of them came from a conversation you deleted all or part of. Relationships inferred from '
    'memories, learned vocabulary and transcript corrections are included only when everything they cite is a '
    'conversation, memory, task or person in this file. $source_hidden marks a record whose conversation is '
    'hidden or only partly in this file. If a part of that conversation was deleted, links that can quote it are '
    'left out. $undecodable marks a record that could not be read in full. left_out lists collections your '
    'account has that this file does not carry, by internal name.'
)

# Subcollection names the backend only opens below documents outside users/{uid}.
NOT_UNDER_USERS = frozenset(
    {
        'assignments',  # experiments
        'attempts',  # processing attention
        'batch_inputs',  # pendant journal
        'chat_agent_turns',  # usage rows
        'cost_events',  # LLM gateway accounting
        'delivery_chats',
        'dirty',  # dream scheduler
        'epochs',  # pendant journal
        'history',  # rollout cohorts
        'inbound',
        'inbound_chat_heads',
        'inbox',
        'intents',
        'keys',
        'ledger',  # batch ramp
        'lines',
        'maintenance/first_week_summary_outcomes/counts',
        'members',
        'operational_hold_release_plan_shards',
        'operational_hold_releases',
        'operations',
        'pages',
        'pendant_journal_prior_attempts',
        'pendant_journal_work',
        'quota',
        'receipts',
        'record_custody_recoveries',
        'reservations',
        'retry_accounts',
        'reviews',  # apps
        'rows',
        'segments',  # purge jobs
        'speaker_evidence_verification_runs',
        'spend',
        'topics',
        'usage_history',  # apps
        'users',
    }
)


def declared_collections() -> Mapping[str, Export | str]:
    """What an export may call known. The deleted time is not in use before its switch is on."""
    if deleted_time.mode() is deleted_time.Mode.ON:
        return USER_COLLECTIONS
    return {path: entry for path, entry in USER_COLLECTIONS.items() if path != deleted_time.COLLECTION}


def section(name: str) -> dict[str, str]:
    """``{key in the file: path}`` for one section, in declaration order."""
    return {
        entry.key or path: path
        for path, entry in USER_COLLECTIONS.items()
        if isinstance(entry, Export) and entry.section == name
    }


def children(parent: str) -> set[str]:
    return {path.split('/', 1)[1] for path in USER_COLLECTIONS if path.startswith(f'{parent}/')}


# Exported collections whose documents have declared subcollections; the export lists each document's.
PARENTS = tuple(
    path for path, entry in USER_COLLECTIONS.items() if '/' not in path and isinstance(entry, Export) and children(path)
)
