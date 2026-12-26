"""Conversation summary persistence and content-scoped retry fences."""

from database import conversations_v3_leases as leases, summary_attempts, summary_auto_retry_arm
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database.conversations_v3_fence import permits_native_source, wake_repairs
from utils.conversations.v3.finish_stamp import (
    FINALIZATION_FINISH_OBSERVED_AT,
    FINALIZATION_JOB_PATH,
    finalization_finish_stamp,
)
from utils.conversations.v3.live import FINISH_STAMP_FIELD, FINISH_WINDOW_FIELD, finish_stamp_sample
from utils.conversations.v3 import metrics

from copy import deepcopy
import hashlib
import json
import logging
import math
import time
from datetime import datetime, timedelta, timezone
from google.api_core.exceptions import Aborted
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from database import conversation_headroom, conversations, conversations_v3 as store, redis_db
from database.conversations_v3_fence import PersistenceDecline
from database.transcript_pointer import run_preloaded_transaction_with_contention_retry
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    conversation_tombstoned,
    require_active_account,
    require_conversation_not_tombstoned,
)
from database.conversation_processing_result import cleared_native_visibility
from database.owner_edit_fields import ACTION_ITEMS_EDIT_REVISION, EVENTS_EDIT_REVISION
from models.finalization_owner import ENGINE_FIELD, EPOCH_FIELD, python_owns_finalization
from utils.conversations.v3 import Conflict, policy
from utils.conversations import quality_levers, summary_delivery, terminal_settled
from utils.conversations.summary_delivery import present
from utils.conversations.fragment_visibility import is_relevance_discarded
from utils.encryption import encrypt, decrypt
from utils.sync.custody_keep_metrics import record_custody_cohort_signal

logger = logging.getLogger(__name__)

_LIVE_INPUT_SCOPE = (
    'id',
    'created_at',
    'started_at',
    'v3_recording_ids',
    'kind',
    'language',
    'uses_custom_stt',
    'source',
    'data_protection_level',
    'private_cloud_sync_enabled',
)


def _lane(row):
    return 'backfill' if row.get('backfilled') else summary_delivery.lane(row)


def _observe_first_notes(row):
    """After the commit that first set ``v3_notes_written``: the v3 lane's first usable summary."""
    metrics.safe_metric(
        lambda: summary_delivery.observe_processed(
            _lane(row), summary_delivery.processed_latencies(row.get('finished_at'), row.get('arrival_at'), time.time())
        )
    )


def _claim_finalization_finish(tx, collection, stamp, now):
    """Claim this request on its source recording so regrouped output rows share one observation."""
    source_id = stamp.get('recording_id')
    at = stamp.get('at')
    anchor = finalization_finish_stamp(at, now)
    if not anchor or not isinstance(source_id, str) or not source_id or '/' in source_id:
        return None
    source = collection.document(source_id)
    fields = ['recording', 'v3_manual_end', 'deleted', FINISH_STAMP_FIELD, FINALIZATION_FINISH_OBSERVED_AT]
    recording = source.get(transaction=tx, field_paths=fields).to_dict() or {}
    if (
        recording.get('recording') is not True
        or recording.get('v3_manual_end') is not True
        or conversations.is_soft_deleted(recording)
        or recording.get(FINISH_STAMP_FIELD) != anchor
        or recording.get(FINALIZATION_FINISH_OBSERVED_AT) == at
    ):
        return None
    tx.update(source, {FINALIZATION_FINISH_OBSERVED_AT: at})
    return finish_stamp_sample(anchor, now)


def _live_scope(row):
    # Older fingerprints omit this input entirely and must miss even when a
    # previously applied correction has since been removed.
    # A missing cloud sync flag becomes on when a Go upload's audio is saved. No prompt reads it, so that is no change.
    synced = row.get('private_cloud_sync_enabled')
    scope = {key: row.get(key) for key in _LIVE_INPUT_SCOPE}
    scope['private_cloud_sync_enabled'] = True if synced is None else synced
    return {**scope, 'user_corrections': row.get('user_corrections') or []}


def _live_summary_fingerprint(row):
    evidence = {'scope': _live_scope(row), 'speech': processing_hash(row)}
    return hashlib.sha256(json.dumps(evidence, sort_keys=True, default=str).encode()).hexdigest()


def read_live_summary(uid, row, *, exact=False):
    cached = row.get(policy.LIVE_SUMMARY_FIELD)
    if not isinstance(cached, dict) or not policy.live_summary_target(row):
        return None
    count, coverage, ciphertext = cached.get('segments'), cached.get('coverage'), cached.get('ciphertext')
    if (
        type(count) is not int
        or count < 1
        or not isinstance(coverage, datetime)
        or not isinstance(ciphertext, str)
        or coverage > row['finished_at']
    ):
        return None
    segments = row.get('transcript_segments') or []
    if len(segments) < count or (exact and len(segments) != count):
        return None
    covered = {**row, 'transcript_segments': segments[:count], 'finished_at': coverage}
    recording_count = cached.get('recording_count')
    if recording_count is not None:
        recording_ids = row.get('v3_recording_ids')
        if (
            not isinstance(recording_ids, list)
            or type(recording_count) is not int
            or not 0 < recording_count <= len(recording_ids)
        ):
            return None
        covered['v3_recording_ids'] = recording_ids[:recording_count]
    if cached.get('input') != _live_summary_fingerprint(covered):
        return None
    if len(segments) > count and not _strict_live_append(covered, row):
        return None
    plaintext = decrypt(ciphertext, uid)
    if plaintext == ciphertext:
        return None
    try:
        structured = json.loads(plaintext)
    except (TypeError, ValueError):
        return None
    if not isinstance(structured, dict) or not present(structured):
        return None
    return {'structured': structured, 'summary_covers_through': coverage}


def _strict_live_append(frozen, current):
    if not current or not policy.live_summary_target(current) or current['finished_at'] <= frozen['finished_at']:
        return False
    frozen_scope, current_scope = _live_scope(frozen), _live_scope(current)
    old_ids, new_ids = frozen_scope.get('v3_recording_ids'), current_scope.get('v3_recording_ids')
    if isinstance(old_ids, list) and old_ids and isinstance(new_ids, list):
        current_scope['v3_recording_ids'] = new_ids[: len(old_ids)]
    if frozen_scope != current_scope:
        return False
    before, after = frozen.get('transcript_segments') or [], current.get('transcript_segments') or []
    if not before or len(after) <= len(before) or after[: len(before)] != before:
        return False
    ends = [segment.get('end') for segment in before]
    if any(type(end) not in (int, float) or not math.isfinite(end) for end in ends):
        return False
    boundary = max(max(ends), (frozen['finished_at'] - frozen['started_at']).total_seconds())
    for segment in after[len(before) :]:
        start, end = segment.get('start'), segment.get('end')
        if (
            type(start) not in (int, float)
            or type(end) not in (int, float)
            or not math.isfinite(start)
            or not math.isfinite(end)
            or not boundary <= start <= end
            or end <= boundary
        ):
            return False
    return True


_STALE_NATIVE_SOURCE = object()


def admit_native_summary(uid, cid, token, revision, *, firestore_client=None):
    """Check a foreground native source before paid work; persist any stale rearm."""
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)
    held = leases.lease_ref(client, uid, 'summary-' + cid)

    repairs = []

    @firestore.transactional
    def admit(tx):
        repairs.clear()
        snapshot = ref.get(transaction=tx)
        lease = held.get(transaction=tx).to_dict() or {}
        row = snapshot.to_dict() or {}
        return bool(
            snapshot.exists
            and snapshot.update_time == revision
            and python_owns_finalization(row)
            and lease.get('token') == token
            and lease.get('until')
            and lease['until'] > datetime.now(timezone.utc)
            and row.get(policy.NATIVE_MANUAL_BINDING)
            and permits_native_source(tx, client, uid, row, repairs=repairs)
        )

    result = admit(client.transaction())
    wake_repairs(uid, repairs)
    return result


def summary_projection_ready(row):
    # The display reader removes original_text on fallback. Never summarize that fallback.
    if not row.get('has_transcript_corrections'):
        return True
    segments = row.get('transcript_segments')
    return bool(segments) and all('original_text' in segment for segment in segments)


def check_summary_edits(uid, cid, current, before, tx, client):
    # Older editors removed sections without stamping user_overview. Check the raw row,
    # before model defaults can turn a missing sections field into an empty list.
    if summary_delivery.unmarked_owner_overview(current):
        raise Conflict('summary_source_changed')
    # An unlocked preview or a cached worker draft may already contain the owner's
    # previous text. Reject that draft even when the replacement is an empty string.
    if before:
        prior, stored = before.get('structured') or {}, current.get('structured') or {}
        for field in ('title', 'overview'):
            key = 'user_' + field
            if (current.get(key) or '').strip():
                continue
            if (before.get(key) or '').strip() or (
                not (stored.get(field) or '').strip()
                and (
                    bool((prior.get(field) or '').strip())
                    or (field not in prior and field in stored and key in current)
                )
            ):
                raise Conflict('summary_owner_cleared')
    if not current.get('has_transcript_corrections'):
        if before and before.get('has_transcript_corrections'):
            raise Conflict('summary_edit_changed')
        return
    if not before:
        raise Conflict('summary_source_changed')
    if not summary_projection_ready(before):
        raise Conflict('summary_source_changed')

    from database import review_store
    from utils.agent_capabilities.transcripts import apply_entries, load_entries, originals

    segments = before.get('transcript_segments') or []
    overlay = current.get('transcript_correction_overlay')
    try:
        # A legacy edit can change without touching the conversation's update time.
        edits = (
            load_entries(uid, cid, firestore_client=client, transaction=tx)
            if overlay is None
            else review_store.require_doc(uid, overlay)['source']
        )
        projected = apply_entries(originals(segments), edits)
    except Aborted:
        raise  # Firestore retries the transaction on contention.
    except Exception as error:
        # A failed read or decode isn't a model failure. Never arm a retry on fallback speech.
        raise Conflict('summary_edit_unavailable') from error
    if projected != segments:
        raise Conflict('summary_edit_changed')


def _same_summary_input(before: dict, current: dict) -> bool:
    """A rewrite can change the ciphertext without changing the transcript."""
    missing = object()
    return all(
        before.get(key, missing) == current.get(key, missing)
        for key in ('transcript_segments', 'sync_content_revision', 'v3_clean_of_deletions')
    )


def store_summary(
    uid,
    cid,
    token,
    revision,
    structured,
    covers,
    *,
    summary_input=None,
    live_input=None,
    committed=None,
    firestore_client=None,
):
    client = firestore_client or store.get_firestore_client()
    ref, held = store.user_conversations(client, uid).document(cid), leases.lease_ref(client, uid, 'summary-' + cid)
    live_cache = None
    draft = {}
    if not present(structured):
        raise Conflict('summary_empty')
    if live_input is not None:
        live_cache = {
            'input': _live_summary_fingerprint(live_input),
            **({'recording_count': len(live_input['v3_recording_ids'])} if live_input.get('v3_recording_ids') else {}),
            'coverage': covers,
            'segments': len(live_input['transcript_segments']),
            'ciphertext': encrypt(json.dumps(structured, default=str), uid),
        }
    else:
        draft = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage] -- reuse the authoritative encryption codec
            # Generated notes always carry sections, even when only an overview was produced.
            {'structured': {'sections': [], **structured}},
            uid,
            'enhanced',
            allow_offload=False,
        )
    settle_enabled = terminal_settled.serving(uid)
    first_notes = {}
    telemetry = {}

    repairs = []

    @firestore.transactional
    def persist(tx):
        repairs.clear()
        first_notes.clear()
        telemetry.clear()
        snapshot = ref.get(transaction=tx)
        deletion = account_deletion_document(uid, firestore_client=client).get(transaction=tx)
        if account_deletion_marker_blocks_access(
            marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
        ):
            raise Conflict('account_deletion')
        lease = held.get(transaction=tx).to_dict() or {}
        current = snapshot.to_dict() or {}
        if (
            not snapshot.exists
            or not python_owns_finalization(current)
            or current.get('deleted')
            or current.get('is_locked')
            or lease.get('token') != token
            or not lease.get('until')
            or lease['until'] <= datetime.now(timezone.utc)
        ):
            raise Conflict('summary_source_changed')
        if conversation_tombstoned(tx, client, uid, cid):
            raise Conflict('summary_source_changed')
        if live_input is not None:
            if not policy.live_summary_target(current) or (
                snapshot.update_time != revision
                and not _strict_live_append(live_input, store.decode_row(uid, snapshot))
            ):
                raise Conflict('summary_source_changed')
            tx.update(ref, {policy.LIVE_SUMMARY_FIELD: live_cache})
            return False
        check_summary_edits(uid, cid, current, summary_input, tx, client)
        if current.get('home_hidden') or current.get('discarded') or current.get('sync_merged_into'):
            raise Conflict('summary_source_changed')
        if snapshot.update_time != revision:
            if summary_input is None:
                raise Conflict('summary_source_changed')
            decoded = store.decode_row(uid, snapshot)
            if decoded is None or not _same_summary_input(summary_input, decoded):
                raise Conflict('summary_source_changed')
        end_repair = conversations.end_record_repair(uid, current)
        if end_repair is None:
            raise Conflict('summary_transcript_pending')
        if not permits_native_source(tx, client, uid, current, repairs=repairs):
            return _STALE_NATIVE_SOURCE
        # The owner can edit these lists while notes are being generated, including clearing the last item.
        # Contention may run persist again after the owner clears an override.
        patch = deepcopy(draft)
        stored = current.get('structured') or {}
        original = (summary_input or {}).get('structured') or {}
        # Accepting a task adds its link without advancing the list's edit revision.
        if (
            current.get(ACTION_ITEMS_EDIT_REVISION)
            or (summary_input is not None and stored.get('action_items') != original.get('action_items'))
            or any(isinstance(item, dict) and item.get('target_task_id') for item in stored.get('action_items') or [])
        ):
            patch['structured']['action_items'] = stored.get('action_items', [])
        if (
            current.get(EVENTS_EDIT_REVISION)
            or conversations.has_created_calendar_events(stored)
            or (summary_input is not None and stored.get('events') != original.get('events'))
        ):
            patch['structured']['events'] = stored.get('events', [])
        if current.get('user_overview'):
            # The user's own summary stands alone: shared pages show sections first.
            patch['structured'].update(overview=current['user_overview'], sections=[])
        if current.get('title_locked'):
            # A stale or compound locked title may take the first settling notes title (retitle.polishes).
            patch['structured']['title'] = quality_levers.synthesized_title(
                current,
                (current.get('structured') or {}).get('title', ''),
                patch['structured'].get('title'),
                overview=patch['structured'].get('overview') or '',
            )
            patch['structured']['emoji'] = (current.get('structured') or {}).get('emoji', '')
        if owner_title := conversations.effective_user_title(current.get('user_title')):
            patch['structured']['title'] = owner_title
        # The scoped reconcile may time out while its outline is still running.
        # A successful scoped reconcile can also have locked the card before notes are written.
        # Finish either explicit Open path here while retaining any other owed processing.
        was_unlocked = current.get('v3_unlocked')
        open_lock = (
            {
                'status': 'completed',
                'v3_unlocked': False,
                'v3_open_locked': True,
                'v3_process_pending': bool(was_unlocked or current.get('v3_process_pending')),
            }
            if current.get('v3_derived')
            and (was_unlocked or (current.get('v3_open_locked') and current.get('status') == 'processing'))
            else {}
        )
        if (
            current.get('v3_derived')
            and current.get('status') == 'processing'
            and not open_lock
            and not current.get('v3_process_pending')
            and not current.get('v3_backfill_process_pending')
            and not current.get('summary_due_at')
            and not policy.awaiting_end_transcript(current)
        ):
            open_lock['status'] = 'completed'
        terminal_settled.stamp(current, open_lock, now=datetime.now(timezone.utc), enabled=settle_enabled)
        settled = current.get('v3_derived') and (bool(open_lock) or current.get('status') != 'in_progress')
        has_notes = present(patch['structured'])
        if not has_notes:
            raise Conflict('summary_empty')
        visibility_receipt = policy.native_manual_notes_receipt(current) if settled and has_notes else None
        clearing = cleared_native_visibility(current, has_notes=has_notes)
        if settled and not current.get('v3_notes_written'):
            first_notes.update(current)
        if settled and has_notes:
            if metrics.first_summary_store(current):
                telemetry['stored'] = current
            if metrics.first_summary_display(current):
                telemetry['shown'] = current
        # On-open notes are a notes write too: a row whose background notes failed and the user then
        # opened owes the same single created delivery once it is visible and completed.
        armed = bool(
            settled
            and not clearing
            and policy.created_eligible(
                {
                    **current,
                    **open_lock,
                    **end_repair,
                    'v3_notes_written': True,
                    'v3_process_failed': False,
                    'tile_state': 'done',
                }
            )
        )
        changes = {
            **patch,
            **open_lock,
            **end_repair,
            'summary_covers_through': covers,
            **({'v3_process_attempts': 0} if current.get('v3_process_attempts') else {}),
            **({'tile_state': 'done', 'v3_process_failed': False, 'summary_retryable': False} if settled else {}),
            **(
                {'title_locked': True}
                if current.get('v3_derived') and not current.get('home_hidden') and patch['structured'].get('title')
                else {}
            ),
            **({'v3_notes_written': True} if settled else {}),
            **({policy.NATIVE_MANUAL_NOTES_VISIBILITY: visibility_receipt} if visibility_receipt else {}),
            **({'v3_created_pending': True} if armed else {}),
            **clearing,
            **metrics.first_title_stamp(current, patch, datetime.now(timezone.utc)),
        }
        conversation_headroom.make_space(tx, ref, uid, current, changes)
        tx.update(ref, changes)
        return armed, patch['structured']

    with bump_conversation_epoch(uid, cid, writer=EpochWriter.V3_PROJECTION):
        armed = run_preloaded_transaction_with_contention_retry(client, persist)
    wake_repairs(uid, repairs)
    if armed is _STALE_NATIVE_SOURCE:
        raise Conflict('summary_source_changed')
    if live_input is None:
        armed, saved = armed
        if committed is not None:
            committed.update(saved)
    if 'stored' in telemetry:
        metrics.safe_metric(lambda: metrics.observe_server_to_summary(telemetry['stored'], datetime.now(timezone.utc)))
    if 'shown' in telemetry:
        metrics.safe_metric(lambda: metrics.observe_end_to_done(telemetry['shown'], 'on_open'))
    if first_notes:
        _observe_first_notes(first_notes)
    return armed


PROCESS_DECLINE_BACKOFF = timedelta(minutes=15)


def settle_processing(
    uid,
    cid,
    token,
    revision,
    covers,
    *,
    skipped=False,
    decline: PersistenceDecline | None = None,
    notes=False,
    content_hash=None,
    word_floor_outcomes: tuple[bool, bool] | None = None,
    tail_words: int | None = None,
    memory_hash: str | None = None,
    end_requested_at: datetime | None = None,
    end_tapped_at: datetime | None = None,
    firestore_client=None,
):
    """Settle one processing attempt; `notes` marks a completed notes write (arms the created delivery).

    ``end_requested_at`` is the arrival of the End request that ended this conversation
    (utils/conversations/v3/end_requests.py), for every account. It is stamped once, in this same write, on
    a row that does not carry it yet; nothing but measurement reads it. None writes nothing.
    ``end_tapped_at`` is the tap instant that request carried, stamped only together with it.

    A skipped pass that names its ``content_hash`` settles only that content.

    ``memory_hash`` is set when this pass left memory extraction out for its own stage
    (utils/conversations/v3/handoff.py): the settle then arms ``v3_memory_pending`` for the content the
    pass read, in the same transaction that marks the summary done. None (always, unless the account's
    stages are split) writes nothing.

    Reliability experiment ``live_words_cascade``: ``tail_words`` is not None when the notes just written
    read the phone's live tail of the End that closed this conversation (``note_summary_tail`` has
    stamped the count). Stored speech that landed while the pass ran normally fails the settle
    (``processing_source_changed``) and the notes are written again. When the grouping pass marked every
    such landing as speech the tail had already shown the notes (``v3_tail_absorbed``), the settle stands
    instead and covers the conversation as it is now. None (always, when the experiment is off) keeps the
    baseline rule.

    A settle is not a failure, so it clears the content-scoped attempt budget: the budget counts
    consecutive failures, and a later pass on unchanged content must start from zero instead of
    inheriting attempts that already succeeded. Returns True when this settle armed the
    conversation-created delivery obligation.
    """
    client = firestore_client or store.get_firestore_client()
    collection = store.user_conversations(client, uid)
    ref = collection.document(cid)
    held = leases.lease_ref(client, uid, 'summary-' + cid)
    # The committed attempt's Finish-to-visible sample; each attempt of the transaction body resets it.
    finish_latency: list = []
    done_rows: list = []

    repairs = []

    @firestore.transactional
    def settle(tx):
        finish_latency.clear()
        done_rows.clear()
        repairs.clear()
        snapshot = ref.get(transaction=tx)
        row = snapshot.to_dict() or {}
        lease = held.get(transaction=tx).to_dict() or {}
        if lease.get('token') != token or not lease.get('until') or lease['until'] <= datetime.now(timezone.utc):
            raise Conflict('processing_source_changed')
        if not row or not python_owns_finalization(row):
            return False, False, None, False, None, None
        if decline is not None:
            # The terminal decision belongs to the exact declined row, not a
            # replacement obligation written between persist and settlement.
            if not row.get('v3_process_pending') or snapshot.update_time != decline.update_time:
                return False, False, None, False, None, None
            if not row.get('deleted') and row.get('sync_content_revision') != revision:
                return False, False, None, False, None, None
            if decline.transient:
                # Planned backfill owns its own continuation and attempt budget.
                if not row.get('v3_backfill_process_pending'):
                    tx.update(ref, {'v3_process_retry_after': datetime.now(timezone.utc) + PROCESS_DECLINE_BACKOFF})
                return False, False, None, False, None, None
        if not skipped and not row.get('deleted') and not permits_native_source(tx, client, uid, row, repairs=repairs):
            return _STALE_NATIVE_SOURCE
        absorbed_landing = False
        if (not skipped or content_hash) and not row.get('deleted') and row.get('sync_content_revision') != revision:
            decoded = store.decode_row(uid, snapshot)
            if not content_hash or processing_hash(decoded) != content_hash:
                if tail_words is None or not tail_absorbed(row, revision):
                    raise Conflict('processing_source_changed')
                absorbed_landing = True
        written = bool(notes and not skipped and not row.get('deleted'))
        armed = written and policy.created_eligible(
            {**row, 'v3_notes_written': True, 'v3_process_failed': False, 'v3_process_pending': False}
        )
        settled = (
            not skipped
            and not row.get('deleted')
            and row.get('status') == 'completed'
            and row.get('v3_process_pending') is True
        )
        if settled and written and metrics.has_committed_summary(row) and metrics.first_summary_display(row):
            done_rows.append(row)
        manual_visibility = None
        if (
            settled
            and row.get('v3_derived')
            and row.get('manual_end')
            and not row.get('backfilled')
            and not row.get('discarded')
        ):
            # Same row filters as the Home feed (database/home_feed._visible) for a derived row.
            visible = (
                not row.get('sync_merged_into')
                and not is_relevance_discarded(row)
                and conversations.is_visible_conversation(row, hide_home=True, presentation=True)
            )
            first_home_settle = not row.get('v3_manual_end_home_counted')
            if first_home_settle:
                kind = row.get('kind') if row.get('kind') in metrics.MANUAL_END_KINDS else 'other'
                manual_visibility = ('visible' if visible else 'hidden', kind)
            stamp = row.get(FINISH_STAMP_FIELD)
            sample = None
            if visible and isinstance(stamp, dict):
                now = datetime.now(timezone.utc)
                if stamp.get('path') == FINALIZATION_JOB_PATH:
                    if written or row.get('v3_notes_written'):
                        sample = _claim_finalization_finish(tx, collection, stamp, now)
                elif first_home_settle:
                    sample = finish_stamp_sample(stamp, now)
            if sample is not None:
                finish_latency.append(sample)
        tx.update(
            ref,
            {
                'v3_process_pending': False,
                'v3_process_attempts': 0,
                **({'v3_process_retry_after': None} if row.get('v3_process_retry_after') else {}),
                'tile_state': 'done',
                # Nothing else completes a discarded row whose pass was skipped.
                **({'status': 'completed'} if skipped and content_hash and row.get('discarded') else {}),
                'v3_process_failed': False,
                'v3_process_failure_reason': None,
                'summary_retryable': False,
                **(
                    {'summary_covers_through': row.get('finished_at') if absorbed_landing else covers}
                    if not skipped and not row.get('deleted')
                    else {}
                ),
                **(
                    {'title_locked': True}
                    if not skipped and not row.get('home_hidden') and (row.get('structured') or {}).get('title')
                    else {}
                ),
                # A quiet repair writes only notes. Its memories come from their own stage, which sends nothing.
                **(memory_patch(content_hash) if written and row.get('v3_quiet_repair') else {}),
                **({'v3_notes_written': True} if written else {}),
                **({'v3_created_pending': True} if armed else {}),
                **(memory_patch(memory_hash) if memory_hash and not skipped and not row.get('deleted') else {}),
                # First settlement only: a late rewrite re-settles the same row and must not count again.
                **({'v3_manual_end_home_counted': True} if manual_visibility is not None else {}),
                **(
                    {
                        metrics.END_REQUESTED_FIELD: end_requested_at,
                        **({metrics.END_TAPPED_FIELD: end_tapped_at} if end_tapped_at is not None else {}),
                    }
                    if end_requested_at is not None and not skipped and not row.get(metrics.END_REQUESTED_FIELD)
                    else {}
                ),
            },
        )
        first = None if row.get('v3_notes_written') else 'notes' if written else 'no_notes' if settled else None
        return (
            armed,
            settled,
            manual_visibility,
            manual_visibility is not None and row.get(FINISH_WINDOW_FIELD) == cid,
            (first, row) if first else None,
            decline.reason if decline is not None else None,
        )

    result = run_preloaded_transaction_with_contention_retry(client, settle)
    wake_repairs(uid, repairs)
    if result is _STALE_NATIVE_SOURCE:
        raise Conflict('processing_source_changed')
    armed, settled, manual_visibility, finish_settled, outcome, skipped_reason = result
    if skipped_reason is not None:
        metrics.safe_metric(lambda: metrics.RECONCILES.labels('processing_skipped_' + skipped_reason).inc())
    if outcome is not None:
        first, row = outcome
        if first == 'notes':
            _observe_first_notes(row)
        else:
            metrics.safe_metric(lambda: summary_delivery.SETTLED_UNSUMMARIZED.labels(_lane(row), first).inc())
    if manual_visibility is not None:
        metrics.safe_metric(lambda: metrics.MANUAL_END_HOME.labels(*manual_visibility).inc())
        record_custody_cohort_signal(uid, f'manual_end_home_{manual_visibility[0]}')
    if finish_settled:
        metrics.safe_metric(lambda: metrics.FINISH_NO_POINTER.labels('settled').inc())
    for row in done_rows:
        metrics.safe_metric(lambda: metrics.observe_end_to_done(row, 'settle'))
    for path, seconds in finish_latency:
        metrics.safe_metric(lambda: metrics.observe_finish_to_visible(path, seconds, uid))
    if settled and word_floor_outcomes is not None:
        metrics.safe_metric(lambda: metrics.observe_word_floor(*word_floor_outcomes))
    return armed


TAIL_WORDS_FIELD = 'v3_summary_tail_words'
TAIL_ABSORBED_FIELD = 'v3_tail_absorbed'
TAIL_SINCE_FIELD = 'v3_summary_tail_since'


def tail_absorbed(row, revision) -> bool:
    """Whether every change of ``row`` since ``revision`` is stored speech its notes already read as live tail.

    The grouping pass stamps ``v3_tail_absorbed`` = {from, to} when a landing adds no words beyond the tail
    credit: the revisions ``from``..``to`` differ only by such landings. A landing that goes beyond it
    moves the revision on without the stamp, so the stamp no longer reaches the current revision.
    """
    mark = row.get(TAIL_ABSORBED_FIELD)
    if not isinstance(mark, dict) or not isinstance(revision, int):
        return False
    start, end = mark.get('from'), mark.get('to')
    return (
        isinstance(start, int) and isinstance(end, int) and start <= revision <= end == row.get('sync_content_revision')
    )


def note_summary_tail(uid, cid, token, words, since=None, *, firestore_client=None) -> bool:
    """Stamp how many words of the phone's live tail the notes just stored used (a number, never text).

    Reliability experiment ``live_words_cascade``. Written by the summary pass under its lease before it
    writes the notes, because the batch text for the same speech usually lands seconds later, before the
    pass settles: the grouping pass must already find the count to know that speech is not new to the
    notes. Returns True when it wrote; a row whose count already equals ``words`` (a conversation without
    a tail included) is left alone.
    """
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)
    held = leases.lease_ref(client, uid, 'summary-' + cid)

    @firestore.transactional
    def note(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        lease = held.get(transaction=tx).to_dict() or {}
        if lease.get('token') != token or not lease.get('until') or lease['until'] <= datetime.now(timezone.utc):
            return False
        if not row or not python_owns_finalization(row) or row.get('deleted'):
            return False
        marked = row.get(TAIL_ABSORBED_FIELD) is not None
        same = int(row.get(TAIL_WORDS_FIELD) or 0) == int(words) and row.get(TAIL_SINCE_FIELD) == since
        if same and not marked:
            return False
        # A mark left by an earlier summary of this conversation says nothing about this one.
        tx.update(
            ref,
            {
                TAIL_WORDS_FIELD: int(words),
                # When the first of those words was spoken: stored speech from there on is the tail's.
                TAIL_SINCE_FIELD: since,
                **({TAIL_ABSORBED_FIELD: None} if marked else {}),
            },
        )
        return True

    return note(client.transaction())


def show_summary_stored(uid, cid, token, *, firestore_client=None):
    """Show a row as done once its summary is stored, while the pass that wrote it is still running.

    Reliability experiment ``fast_end_feedback``. Only the visible state moves. The processing
    obligation (``v3_process_pending``), the attempt budget, the coverage stamp, the title lock and the
    created delivery stay with ``settle_processing`` at the end of the pass, so work that fails after
    this point is retried exactly as before (the next attempt shows ``writing`` again). Returns True
    when it wrote; any row that is not a freshly written summary under this pass's lease is left alone.
    """
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)
    held = leases.lease_ref(client, uid, 'summary-' + cid)

    @firestore.transactional
    def show(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        lease = held.get(transaction=tx).to_dict() or {}
        if lease.get('token') != token or not lease.get('until') or lease['until'] <= datetime.now(timezone.utc):
            return False, None
        if (
            not row
            or not python_owns_finalization(row)
            or row.get('deleted')
            or row.get('status') != 'completed'
            or row.get('tile_state') != 'writing'
            or row.get('v3_process_pending') is not True
            or not row.get('summary_output_present')
        ):
            return False, None
        first_show = metrics.has_committed_summary(row) and metrics.first_summary_display(row)
        tx.update(ref, {'tile_state': 'done', **({metrics.EARLY_DONE_FIELD: True} if first_show else {})})
        return True, row if first_show else None

    shown, first_row = show(client.transaction())
    if first_row is not None:
        metrics.safe_metric(lambda: metrics.observe_end_to_done(first_row, 'early'))
    return shown


CREATED_CLAIM = timedelta(minutes=5)
CREATED_MAX_ATTEMPTS = 5
CREATED_PAGE = 8


def pending_created(uid, *, firestore_client=None):
    """Owed conversation-created deliveries for one owner (collection-scoped, bounded)."""
    client = firestore_client or store.get_firestore_client()
    query = store.user_conversations(client, uid).where(filter=FieldFilter('v3_created_pending', '==', True))
    ids = []
    page = query
    while True:
        page_size = CREATED_PAGE - len(ids)
        snapshots = list(page.limit(page_size).stream())
        ids.extend(snapshot.id for snapshot in snapshots if python_owns_finalization(snapshot.to_dict() or {}))
        if len(ids) >= CREATED_PAGE or len(snapshots) < page_size:
            return ids
        # A full page including parked deliveries can hide Python work behind it.
        page = query.start_after(snapshots[-1])


def claim_created(uid, cid, *, firestore_client=None):
    """Claim one owed delivery for a bounded lease; returns the attempt number or None.

    A row that stopped qualifying (deleted, hidden, locked, discarded, already delivered) drops the
    obligation instead of delivering. A live claim held by another worker is left alone.
    """
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)

    @firestore.transactional
    def claim(tx):
        snapshot = ref.get(transaction=tx)
        row = snapshot.to_dict() or {}
        if not snapshot.exists or not python_owns_finalization(row) or not row.get('v3_created_pending'):
            return None
        now = datetime.now(timezone.utc)
        if not policy.created_eligible(row):
            tx.update(ref, {'v3_created_pending': False, 'v3_created_claim_until': None})
            return None
        if row.get('v3_created_claim_until') and row['v3_created_claim_until'] > now:
            return None
        attempt = int(row.get('v3_created_attempts') or 0) + 1
        if attempt > CREATED_MAX_ATTEMPTS + 1:
            # The final delivery attempt drops failures itself; this bounds a row whose read or
            # claim keeps failing outside the delivery so it never cycles the owner's wakes forever.
            tx.update(ref, {'v3_created_pending': False, 'v3_created_claim_until': None})
            return None
        tx.update(ref, {'v3_created_attempts': attempt, 'v3_created_claim_until': now + CREATED_CLAIM})
        return attempt

    return run_preloaded_transaction_with_contention_retry(client, claim)


def finish_created(uid, cid, attempt, *, delivered, dropped=False, firestore_client=None):
    """Record the delivery, drop an obligation the row no longer qualifies for, or release the claim.

    Fenced by the attempt number so a superseded claimant cannot settle a successor's attempt.
    """
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)

    @firestore.transactional
    def finish(tx):
        snapshot = ref.get(transaction=tx)
        row = snapshot.to_dict() or {}
        if (
            not snapshot.exists
            or not python_owns_finalization(row)
            or int(row.get('v3_created_attempts') or 0) != attempt
        ):
            return False
        if delivered:
            tx.update(
                ref,
                {
                    'v3_created_pending': False,
                    'v3_created_claim_until': None,
                    'v3_created_delivered_at': datetime.now(timezone.utc),
                },
            )
        elif dropped:
            tx.update(ref, {'v3_created_pending': False, 'v3_created_claim_until': None})
        else:
            tx.update(ref, {'v3_created_claim_until': None})
        return True

    return run_preloaded_transaction_with_contention_retry(client, finish)


MEMORY_CLAIM = timedelta(minutes=5)
MEMORY_MAX_ATTEMPTS = 5
MEMORY_PAGE = 64
MEMORY_PENDING_FIELD = 'v3_memory_pending'


def memory_patch(content_hash):
    """Arm one memory extraction for the content a summary pass just read (a later pass arms it again)."""
    return {
        MEMORY_PENDING_FIELD: True,
        'v3_memory_hash': content_hash,
        'v3_memory_attempts': 0,
        'v3_memory_claim_until': None,
    }


_MEMORY_CLEARED = {MEMORY_PENDING_FIELD: False, 'v3_memory_claim_until': None}


MEMORY_LOCK_SECONDS = 300
_RELEASE_MEMORY_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
else
    return 0
end
"""


def _memory_lock_key(uid):
    return f'users:{uid}:v3_memory_extraction_lock'


def acquire_memory_lock(uid, token) -> bool:
    """One memory extraction per owner at a time (utils/conversations/v3/memory.py), in Redis.

    Extractions for one owner contend on the owner's memory state: run together they lose each other's
    compare-and-set and repeat their model calls. That costs retries, never data, so this fails open: an
    unreachable Redis lets the extraction run. The lock expires by itself after ``MEMORY_LOCK_SECONDS``.
    """
    try:
        return redis_db.r.set(_memory_lock_key(uid), token, ex=MEMORY_LOCK_SECONDS, nx=True) is not None
    except Exception as error:
        logger.warning('event=v3_memory_lock outcome=unavailable exception_type=%s', type(error).__name__)
        return True


def release_memory_lock(uid, token) -> None:
    """Release the owner's lock only while this token holds it."""
    try:
        redis_db.r.eval(_RELEASE_MEMORY_LOCK, 1, _memory_lock_key(uid), token)
    except Exception as error:
        logger.warning('event=v3_memory_lock outcome=release_failed exception_type=%s', type(error).__name__)


def pending_memory(uid, *, firestore_client=None, include_claimed=False):
    """Owed memory extractions for one owner: ``(conversation id, content hash, attempts)``, bounded.

    Collection-scoped like ``pending_created``. Left out: a row whose summary is owed again (that
    summary's settle arms the extraction for the final text). A queue drain includes live claims so
    their retryable outcome goes back to Cloud Tasks.
    """
    client = firestore_client or store.get_firestore_client()
    query = (
        store.user_conversations(client, uid)
        .where(filter=FieldFilter(MEMORY_PENDING_FIELD, '==', True))
        .select(
            (
                'v3_memory_claim_until',
                'v3_process_pending',
                'v3_memory_hash',
                'v3_memory_attempts',
                ENGINE_FIELD,
                EPOCH_FIELD,
            )
        )
    )
    now = datetime.now(timezone.utc)
    owed = []
    page = query
    while True:
        page_size = MEMORY_PAGE - len(owed)
        snapshots = list(page.limit(page_size).stream())
        for snapshot in snapshots:
            row = snapshot.to_dict() or {}
            claimed = row.get('v3_memory_claim_until')
            if (
                python_owns_finalization(row)
                and not row.get('v3_process_pending')
                and (include_claimed or not (isinstance(claimed, datetime) and claimed > now))
            ):
                owed.append((snapshot.id, row.get('v3_memory_hash'), int(row.get('v3_memory_attempts') or 0)))
        if len(owed) >= MEMORY_PAGE or len(snapshots) < page_size:
            return owed
        page = query.start_after(snapshots[-1])


class _Claimed:
    """Falsy outcome of ``claim_memory``: another worker holds a live claim on the extraction."""

    def __bool__(self):
        return False


CLAIMED = _Claimed()


def require_memory_source_active(uid, cid, *, firestore_client=None, transaction=None):
    """Apply the canonical deletion fences before starting work on an owed extraction."""
    client = firestore_client or store.get_firestore_client()
    require_active_account(transaction, client, uid)
    require_conversation_not_tombstoned(transaction, client, uid, cid)


def _clear_memory_pending_for_fenced_source(transaction, ref):
    snapshot = ref.get(
        transaction=transaction,
        field_paths=[MEMORY_PENDING_FIELD, ENGINE_FIELD, EPOCH_FIELD],
    )
    row = snapshot.to_dict() or {}
    if not snapshot.exists or not python_owns_finalization(row) or not row.get(MEMORY_PENDING_FIELD):
        return False
    transaction.update(ref, _MEMORY_CLEARED)
    return True


def clear_memory_if_fenced(uid, cid, *, firestore_client=None):
    """Drop an owed marker only if deletion authority still fences its source in this transaction."""
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)

    @firestore.transactional
    def clear(tx):
        try:
            require_memory_source_active(uid, cid, firestore_client=client, transaction=tx)
        except ConversationEffectFenced:
            return _clear_memory_pending_for_fenced_source(tx, ref)
        return False

    return run_preloaded_transaction_with_contention_retry(client, clear)


def claim_memory(uid, cid, *, firestore_client=None):
    """Claim one owed memory extraction; returns ``(attempt, content hash, row)``, ``CLAIMED`` or None.

    The claim is the extraction's only lock on the conversation, so the summary of the same
    conversation never waits for it. ``row`` is the decoded conversation the claim read: what the
    extraction reads. ``CLAIMED``: another worker holds a live claim. None: nothing to do now, because
    nothing is owed, or a summary rewrite is owed (the marker stays for that rewrite's settle), or the
    row stopped qualifying or ran out of attempts, which drops the obligation. A deletion fence clears
    the marker transactionally so the redrive sweep does not scan it forever.
    """
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)
    dropped = []

    @firestore.transactional
    def claim(tx):
        dropped.clear()
        marker_snapshot = ref.get(
            transaction=tx,
            field_paths=[MEMORY_PENDING_FIELD, ENGINE_FIELD, EPOCH_FIELD],
        )
        marker_row = marker_snapshot.to_dict() or {}
        if (
            not marker_snapshot.exists
            or not python_owns_finalization(marker_row)
            or not marker_row.get(MEMORY_PENDING_FIELD)
        ):
            return None
        try:
            require_memory_source_active(uid, cid, firestore_client=client, transaction=tx)
        except ConversationEffectFenced:
            tx.update(ref, _MEMORY_CLEARED)
            dropped.append('fenced')
            return None
        snapshot = ref.get(transaction=tx)
        row = snapshot.to_dict() or {}
        if not snapshot.exists or not python_owns_finalization(row) or not row.get(MEMORY_PENDING_FIELD):
            return None
        if row.get('v3_process_pending'):
            return None
        now = datetime.now(timezone.utc)
        if not policy.memory_eligible(row):
            tx.update(ref, _MEMORY_CLEARED)
            dropped.append('dropped_ineligible')
            return None
        if row.get('v3_memory_claim_until') and row['v3_memory_claim_until'] > now:
            return CLAIMED
        attempt = int(row.get('v3_memory_attempts') or 0) + 1
        if attempt > MEMORY_MAX_ATTEMPTS:
            # Bounds an extraction that keeps failing so it never cycles the owner's tasks forever.
            tx.update(ref, _MEMORY_CLEARED)
            dropped.append('dropped_exhausted')
            return None
        tx.update(ref, {'v3_memory_attempts': attempt, 'v3_memory_claim_until': now + MEMORY_CLAIM})
        return attempt, row.get('v3_memory_hash'), snapshot

    result = run_preloaded_transaction_with_contention_retry(client, claim)
    for outcome in dropped:
        metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels(outcome).inc())
    if not result:
        return result
    attempt, content_hash, snapshot = result
    return attempt, content_hash, store.decode_row(uid, snapshot)


def finish_memory(uid, cid, attempt, content_hash, *, extracted, fenced=False, firestore_client=None):
    """Clear the obligation after an extraction, or release the claim after a failure.

    Fenced by the attempt number and the content hash: a summary that settled while the extraction ran
    armed the marker again (attempts back to zero, a new hash), and that newer obligation is left owed,
    so the memories always end up extracted from the text of the last settled summary.
    Returns True when this call cleared the marker.
    """
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)

    @firestore.transactional
    def finish(tx, fenced):
        if fenced:
            try:
                require_memory_source_active(uid, cid, firestore_client=client, transaction=tx)
            except ConversationEffectFenced:
                snapshot = ref.get(
                    transaction=tx,
                    field_paths=[
                        MEMORY_PENDING_FIELD,
                        'v3_memory_attempts',
                        'v3_memory_hash',
                        ENGINE_FIELD,
                        EPOCH_FIELD,
                    ],
                )
                row = snapshot.to_dict() or {}
                if (
                    snapshot.exists
                    and python_owns_finalization(row)
                    and row.get(MEMORY_PENDING_FIELD)
                    and int(row.get('v3_memory_attempts') or 0) == attempt
                    and row.get('v3_memory_hash') == content_hash
                ):
                    tx.update(ref, _MEMORY_CLEARED)
                    return True
                return False
        snapshot = ref.get(transaction=tx)
        row = snapshot.to_dict() or {}
        if (
            not snapshot.exists
            or not python_owns_finalization(row)
            or not row.get(MEMORY_PENDING_FIELD)
            or int(row.get('v3_memory_attempts') or 0) != attempt
            or row.get('v3_memory_hash') != content_hash
        ):
            return False
        if extracted:
            tx.update(ref, _MEMORY_CLEARED)
            return True
        tx.update(ref, {'v3_memory_claim_until': None})
        return False

    return run_preloaded_transaction_with_contention_retry(client, finish, fenced)


def _ready_note_fields(pending):
    return {
        'tile_state': 'done',
        'summary_retryable': False,
        'v3_process_pending': pending,
        'v3_process_failed': False,
        'v3_process_failure_reason': None,
    }


def processing_hash(row):
    return hashlib.sha256(
        json.dumps(
            {
                'segments': (row or {}).get('transcript_segments') or [],
                'manual_end': bool((row or {}).get('manual_end')),
                'kind': (row or {}).get('kind') or 'conversation',
                **(
                    {policy.NATIVE_MANUAL_BINDING: row[policy.NATIVE_MANUAL_BINDING]}
                    if row and row.get(policy.NATIVE_MANUAL_BINDING)
                    else {}
                ),
            },
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()


class _Terminal:
    """Falsy outcome: no more processing is owed on this input.

    Falsy so a caller that only asks "did this pass begin?" still stops, while the push path can
    tell a settled terminal row from an unavailable one and acknowledge it instead of raising.
    """

    def __bool__(self):
        return False


TERMINAL = _Terminal()


def acquire_open_summary(uid, cid, *, firestore_client=None):
    """Take over a background call without refunding work that may already be paid."""
    return leases.acquire(uid, 'summary-' + cid, promote_llm=True, firestore_client=firestore_client)


def _refund_processing_attempt(tx, ref, row):
    attempts = row.get('v3_process_attempts') or 0
    if (
        row.get('v3_process_pending')
        and attempts > 0
        and not (row.get('deleted') or row.get('is_locked'))
        and python_owns_finalization(row)
    ):
        tx.update(ref, {'v3_process_attempts': attempts - 1})


def refund_processing_attempt(uid, row, token, *, firestore_client=None):
    """Refund a policy yield only while this worker owns the charged summary attempt."""
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(row['id'])
    held = leases.lease_ref(client, uid, 'summary-' + row['id'])
    fingerprint = summary_attempts.fingerprint(row)

    @firestore.transactional
    def refund(tx):
        current = ref.get(transaction=tx).to_dict() or {}
        lease = held.get(transaction=tx).to_dict() or {}
        if lease.get('token') != token or not lease.get('until') or lease['until'] <= datetime.now(timezone.utc):
            raise Conflict('lease_lost')
        if current.get('v3_process_speech_fingerprint') == fingerprint:
            _refund_processing_attempt(tx, ref, current)

    run_preloaded_transaction_with_contention_retry(client, refund)


def begin_processing(
    uid,
    row,
    token,
    *,
    force=False,
    opening=None,
    automatic=False,
    rewrite=False,
    backfill_prior=None,
    firestore_client=None,
):
    """Claim one processing pass: True when it began, TERMINAL when the row is exhausted or marked deleted.

    False means the row cannot be processed right now (missing, deleted or locked). The budget
    counts consecutive attempts on one content fingerprint: `settle_processing` clears it on
    success, so only a run of failures can reach the terminal outcome. Backfill callers can
    capture the fields changed by this attempt so a blocked admission can restore them.
    """
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(row['id'])
    held = leases.lease_ref(client, uid, 'summary-' + row['id'])
    fingerprint = summary_attempts.fingerprint(row)
    legacy = processing_hash(row)

    repairs = []
    failed_row = {}

    @firestore.transactional
    def begin(tx):
        repairs.clear()
        failed_row.clear()
        snapshot = ref.get(transaction=tx)
        current = snapshot.to_dict() or {}
        if opening is not None and snapshot.update_time != opening:
            raise Conflict('summary_source_changed')
        lease = held.get(transaction=tx).to_dict() or {}
        if lease.get('token') != token or lease.get('until', datetime.min.replace(tzinfo=timezone.utc)) <= datetime.now(
            timezone.utc
        ):
            raise Conflict('lease_lost')
        if not current or not python_owns_finalization(current) or current.get('deleted') or current.get('is_locked'):
            return False
        if rewrite:
            # A language rewrite is another paid request under the same lease. Never start
            # a new pass or overwrite a reservation for different speech.
            require_active_account(tx, client, uid)
            count = current.get('v3_process_attempts') or 0
            if (
                current.get('v3_process_speech_fingerprint') != fingerprint
                or not 0 < count < summary_attempts.LIMIT
                or summary_delivery.unmarked_owner_overview(current)
                or conversation_tombstoned(tx, client, uid, row['id'])
            ):
                return False
            tx.update(ref, {'v3_process_attempts': count + 1})
            return True
        if conversation_tombstoned(tx, client, uid, row['id']):
            tx.update(ref, {'v3_process_pending': False, 'tile_state': 'done', 'summary_retryable': False})
            return 'terminal'
        # A queued worker may have read before repair or before a user explicitly retried.
        if bool(current.get('v3_quiet_repair')) != bool(row.get('v3_quiet_repair')):
            return False
        if (
            policy.NATIVE_MANUAL_BINDING in row
            and row.get(policy.NATIVE_MANUAL_BINDING) != current.get(policy.NATIVE_MANUAL_BINDING)
            or not permits_native_source(tx, client, uid, current, repairs=repairs)
        ):
            return False
        if (
            not force
            and opening is None
            and not current.get('v3_backfill_process_pending')
            and not policy.processing_due(current, datetime.now(timezone.utc))
        ):
            return False
        if conversations.end_record_repair(uid, current) is None:
            return False
        attempts = summary_attempts.used(current, fingerprint)
        manual = force and not automatic
        if summary_delivery.unmarked_owner_overview(current) or (not manual and attempts >= summary_attempts.LIMIT):
            if present(current.get('structured') or {}):
                if (
                    current.get('tile_state') != 'done'
                    or current.get('v3_process_pending')
                    or current.get('summary_retryable')
                ):
                    tx.update(ref, {'status': 'completed', **_ready_note_fields(False)})
                return 'terminal'
            exhausted = failure_patch(retryable=bool(row.get('transcript_segments')), reason='attempts_exhausted')
            if any(current.get(field) != value for field, value in exhausted.items()):
                tx.update(ref, exhausted)
            failed_row.update({'id': row['id'], 'backfilled': current.get('backfilled'), **exhausted})
            return 'failed' if not current.get('v3_process_failed') else 'terminal'
        charge = {} if manual else summary_attempts.charge(fingerprint, attempts, legacy=legacy)
        if opening is not None:
            # Charge before dispatch without changing the card or scheduling a worker.
            tx.update(ref, charge)
            return True
        patch = {
            **charge,
            **({'v3_unopened': False} if current.get('v3_unopened') else {}),
            **({'v3_process_retry_after': None} if current.get('v3_process_retry_after') else {}),
            'v3_process_failed': False,
            'v3_process_failure_reason': None,
            'summary_retryable': False,
            'tile_state': 'writing',
            'status': 'processing',
            'v3_process_pending': True,
        }
        if backfill_prior is not None:
            backfill_prior.clear()
            backfill_prior.update({key: current.get(key, firestore.DELETE_FIELD) for key in patch})
        tx.update(ref, patch)
        return True

    with bump_conversation_epoch(uid, row['id'], writer=EpochWriter.V3_PROJECTION):
        result = run_preloaded_transaction_with_contention_retry(client, begin)
    wake_repairs(uid, repairs)
    if result == 'failed':
        metrics.safe_metric(lambda: metrics.terminal_failure('attempts_exhausted'))
        metrics.safe_metric(lambda: summary_delivery.SETTLED_UNSUMMARIZED.labels(_lane(row), 'failed').inc())
    if result in ('failed', 'terminal'):
        return TERMINAL
    return result is True


def failure_patch(*, retryable=True, reason='processing'):
    return {
        'status': 'completed',
        'tile_state': 'failed',
        'summary_retryable': retryable,
        'v3_process_pending': False,
        'v3_process_failed': True,
        'v3_process_failure_reason': reason,
    }


def fail_processing(
    uid,
    cid,
    token,
    revision,
    *,
    content_hash=None,
    retryable=True,
    firestore_client=None,
    edit_refused=False,
    orphan_revision=None,
):
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)
    held = leases.lease_ref(client, uid, 'summary-' + cid)

    settle_enabled = terminal_settled.serving(uid)
    failed_row = {}
    armed_row = {}
    repairs = []

    @firestore.transactional
    def fail(tx):
        failed_row.clear()
        armed_row.clear()
        repairs.clear()
        snapshot = ref.get(transaction=tx)
        if orphan_revision is not None and snapshot.update_time != orphan_revision:
            return False
        row = snapshot.to_dict() or {}
        lease = held.get(transaction=tx).to_dict() or {}
        if lease.get('token') != token or not lease.get('until') or lease['until'] <= datetime.now(timezone.utc):
            raise Conflict('lease_lost')
        if not row or not python_owns_finalization(row) or row.get('deleted'):
            return False
        if row.get('is_locked'):
            tx.update(ref, {'v3_process_pending': False, 'tile_state': 'done', 'v3_process_failed': False})
            return False
        if not permits_native_source(tx, client, uid, row, repairs=repairs):
            return _STALE_NATIVE_SOURCE
        if row.get('sync_content_revision') != revision:
            if not content_hash or processing_hash(store.decode_row(uid, snapshot)) != content_hash:
                raise Conflict('processing_source_changed')
        # A lost commit acknowledgement can mean that the new note already won.
        # Inspect the durable note, not a historical flag or the pre-call snapshot.
        pending = bool(
            edit_refused
            and row.get('v3_process_pending')
            and (row.get('v3_process_attempts') or 0) < summary_attempts.LIMIT
        )
        if present(row.get('structured') or {}):
            if (
                row.get('tile_state') != 'done'
                or row.get('v3_process_pending') != pending
                or row.get('summary_retryable')
            ):
                tx.update(ref, {'status': 'completed', **_ready_note_fields(pending)})
            return False if pending else TERMINAL
        if edit_refused and pending:
            return False
        reason = (
            'attempts_exhausted' if (row.get('v3_process_attempts') or 0) >= summary_attempts.LIMIT else 'processing'
        )
        patch = failure_patch(retryable=retryable, reason=reason)
        tx.update(ref, terminal_settled.stamp(row, patch, now=datetime.now(timezone.utc), enabled=settle_enabled))
        armed_row.update({'id': cid, 'backfilled': row.get('backfilled'), **patch})
        failed_row.update(row)
        return not row.get('v3_process_failed')

    with bump_conversation_epoch(uid, cid, writer=EpochWriter.V3_PROJECTION):
        changed = run_preloaded_transaction_with_contention_retry(client, fail)
    wake_repairs(uid, repairs)
    if changed is _STALE_NATIVE_SOURCE:
        raise Conflict('processing_source_changed')
    if changed and armed_row:
        # A failed retry re-arms too; the sweep's per-input marker refuses a second attempt.
        if not edit_refused and (failed_row.get('v3_process_attempts') or 0) < summary_attempts.LIMIT:
            summary_auto_retry_arm.arm_after_commit(uid, armed_row, firestore_client=client)
    if changed:
        metrics.safe_metric(lambda: metrics.terminal_failure(armed_row['v3_process_failure_reason']))
        if failed_row:
            metrics.safe_metric(lambda: summary_delivery.SETTLED_UNSUMMARIZED.labels(_lane(failed_row), 'failed').inc())
    return TERMINAL if edit_refused and armed_row else changed


def park_backfill_processing(uid, cid, token, prior, *, firestore_client=None):
    """Restore a blocked backfilled attempt without consuming a live processing try."""
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)
    held = leases.lease_ref(client, uid, 'summary-' + cid)

    @firestore.transactional
    def park(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        lease = held.get(transaction=tx).to_dict() or {}
        if lease.get('token') != token or not lease.get('until') or lease['until'] <= datetime.now(timezone.utc):
            raise Conflict('lease_lost')
        if row.get('backfilled') and row.get('v3_process_pending') and not row.get('deleted'):
            patch = {**prior}
            if row.get('v3_backfill_process_pending'):
                patch['v3_process_pending'] = False
            tx.update(ref, patch)

    run_preloaded_transaction_with_contention_retry(client, park)


def settle_backfill_processing(uid, cid, *, failed, max_attempts, firestore_client=None):
    """Clear the backfill notes marker once the live processing writer settled the row.

    A raised attempt parks the row (never left on the live sweep's v3_process_pending) and retries
    on the next backfill drain; after max_attempts it fails like a live exhausted row.
    """
    client = firestore_client or store.get_firestore_client()
    ref = store.user_conversations(client, uid).document(cid)

    @firestore.transactional
    def settle(tx):
        snapshot = ref.get(transaction=tx)
        row = snapshot.to_dict() or {}
        if not snapshot.exists or not python_owns_finalization(row) or not row.get('v3_backfill_process_pending'):
            return 'absent'
        if not failed and not row.get('v3_process_pending'):
            tx.update(ref, {'v3_backfill_process_pending': False})
            # The live writers settled it: notes written, or a terminal failure (attempts exhausted).
            return 'failed' if row.get('v3_process_failed') else 'settled'
        attempts = int(row.get('v3_backfill_attempts') or 0) + 1
        if attempts >= max_attempts:
            tx.update(
                ref,
                {
                    **failure_patch(retryable=bool(row.get('transcript_segments'))),
                    'v3_backfill_process_pending': False,
                    'v3_backfill_attempts': attempts,
                },
            )
            return 'failed'
        tx.update(ref, {'v3_process_pending': False, 'v3_backfill_attempts': attempts})
        return 'retry'

    return run_preloaded_transaction_with_contention_retry(client, settle)
