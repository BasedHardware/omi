"""Bounded v3 reads and transaction-fenced leases/claims; only lifecycle calls commit_projection.
Speech uses the existing conversation codec; cached outlines are encrypted; nothing is cleared after a lost race."""

import copy
import hashlib
import json
import functools
import logging
import os
import time
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from itertools import islice
from typing import Any

from google.api_core.exceptions import DeadlineExceeded, InvalidArgument
from database.conversation_tombstones import DELETE_SCOPE, NOT_BY_PERSON, deletion_metadata, scope_fields
from database.conversation_queue_flow import stage_conversation_flow
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import capture_end as capture_end_store, home_visibility_index, recording_facts
from database.home_feed_fields import sync_hint
from database.conversation_merge_policy import TARGET_JOB, unsafe_speech
from database.conversations_v3_projection_budget import (
    encoded_bytes as _encoded_bytes,
    log_largest_write,
    partition_rows,
)
from database import conversations_v3_outline_cache as outline_cache_storage
from config.firestore_size_limit import firestore_size_limit
from database._client import firestore_failure_reason, get_firestore_client
from database.firestore_retry import FIRESTORE_NO_RETRY
from database import conversation_headroom, transcript_multipart, transcript_part_retirement, transcript_pointer
from database.transcript_pointer import (
    MAX_PRELOAD_DOCUMENTS,
    MultipartTranscriptUnreadable,
    TranscriptBlobAbsent,
    TranscriptSegmentsDecodeError,
    TranscriptShredded,
    run_preloaded_transaction_with_contention_retry,
)
from database import conversations as conversations, conversations_v3_leases as leases, summary_auto_retry_arm
from models.pre_pairing_quarantine import (
    QUARANTINE_EXPIRES_FIELD,
    QUARANTINE_FIELD,
    QUARANTINE_HOLD_FIELD,
    QUARANTINE_REASON,
    is_opened,
    is_pre_pairing_quarantine_held,
    is_pre_pairing_quarantined,
    utc_datetime,
)
from database.conversations_v3_row_codec import (
    CHECKED_ENCODING,
    DEFERRED_PARTS as _DEFERRED_PARTS,
    decode_row,
    encode_row,
    guard_patch,
    guard_sizes,
    guard_staged,
    report_written,
)
from database import conversations_v3_commit_cost as commit_cost
from database import conversations_v3_collisions as collisions
from database.conversations_v3_finish_predecessors import attach as attach_finish_predecessors
from database.conversations_v3_home_owners import NeighbourUpdates, attach as attach_home_owners, validate_final_patches
from database.conversations_v3_undo_removals import removal_ref
from database import conversations_v3_write_equality as write_equality
from database.recurring_voice_privacy import filter_processing_write
from database.home_feed_fields import COMMIT_STAMPED_FIELDS
from database.home_feed_writer import note_stored_conversation
from database.firestore_read_origin import current_read_origin
from database.account_deletion_marker import account_deletion_blocks_user_work, account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from models.finalization_owner import ENGINE_FIELD, EPOCH_FIELD, python_owns_finalization
from utils.encryption import encrypt, decrypt
from utils.firestore_document_size import FIRESTORE_MAX_DOCUMENT_BYTES, estimate_firestore_document_bytes
from utils.home_feed.projection import stamp as stamp_home_display
from database import (
    audio_purge,
    conversation_tombstones,
    go_conversation_purge,
    merged_sources,
    recording_cuts,
    session_audio_purge_jobs,
)
from database.conversation_batch_purge_jobs import arm_fields, job_ref
from database.record_wal_merge import adds_original_claim, original_claims_changed, projection_blocked
from config.record_wal_duplicate import (
    MERGE_PLAN_FIELD,
    MERGE_TARGET_FIELD,
    RETAINED_DONORS_FIELD,
    AUDIO_PURGE_CUSTODY_FIELDS,
    DEVICE_ORIGINAL_IDS_FIELD,
    DEVICE_ORIGINAL_FIELD,
    ORIGINAL_FIELD,
    ORIGINAL_IDS_FIELD,
    PROJECTED_ORIGINAL_IDS_FIELD,
    SETTLED_FIELD,
    has_device_original,
    has_retained_custody,
    holds_original,
)
from config.refactor_modes import pipeline_ledger_enabled
from config.reliability_experiments import TOMBSTONE_CHECK_WRITTEN_ROWS_FLAG_KEY, enabled as experiment
from config.conversations_v3 import (
    bounded_pending_enabled,
    boundary_seconds,
    capture_continuity_enabled,
    commit_lease_renewal_enabled,
    head_set_aside_enabled,
    head_set_aside_filters,
    live_title_enabled,
    multipart_backfill_bound,
    multipart_transcript_write_enabled,
    new_row_photo_marker_enabled,
    settle_older_enabled,
    size_quarantine_filters,
    skip_unchanged_writes_enabled,
    stretch_cohesion_enabled,
    transcript_size_cap_enabled,
)
from config.rollout_cohorts import V3_FULL_CARDS_COHORT, RolloutCohortUnavailable, in_rollout_cohort
from utils.batch_pipeline import empty_transcription
from utils.sync import capture_end
from utils.conversations.v3.outline import (
    DUPLICATE_OVERLAP_SLACK,
    SETTLE_UNTIL,
    SUCCESSOR_HOLD,
    SIBLING_BY_WINDOW,
    UNLOADED_PENDING_SIBLING,
    capture_span_without_transcript,
    device_sync_landing,
    instant,
    settle_older_due,
    shifted,
)
from database.conversations_v3_source_fence import (
    SOURCE_FENCE_FIELDS,
    locking_sync_sources,
    source_fence,
    speech_moved,
    sync_landing_changed,
)
from config.firestore_read_levers import lever_enabled
from utils.conversations import recording_intervals, terminal_settled
from utils.conversations.home_step import PROCESS_STARTED_FIELD
from utils.conversations.v3.budget_group import extend_budget_group, stable_budget_member
from utils.conversations.v3 import (
    Conflict,
    SiblingReads,
    UnlockedPage,
    card_trace,
    metrics,
    policy,
    preview_wakes,
    request_log_trace_id,
    sync_repeats,
    visibility,
)
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

LIMIT = 128


# The live closure's derived rows. A pending recording's own claimants are all needed (a replan of the
# recording must see every row that owns its lines), and one long recording can own hundreds of short
# windows, so the bound is on rows and on their stored speech rather than a small row count.
# Both are env-tunable without a code change (an env edit rolls a new revision);
# CONVERSATIONS_V3_CLOSURE_BY_CLAIMS=off restores the time query around every loaded recording (the closure
# before claims-driven loading). Sources are bounded too: every commit batch rewrites each loaded source, and
# a transaction writes at most 500 documents.
def _env_int(name, default):
    try:
        value = int(os.getenv(name, ''))
    except ValueError:
        return default
    return value if value > 0 else default


DERIVED_LIMIT = _env_int('CONVERSATIONS_V3_DERIVED_LIMIT', 1024)
DERIVED_BYTES = _env_int('CONVERSATIONS_V3_DERIVED_BYTES', 16 * 1024 * 1024)
SOURCE_LIMIT = _env_int('CONVERSATIONS_V3_SOURCE_LIMIT', 400)


def _env_allowance(name, default):
    try:
        value = int(os.getenv(name, ''))
    except ValueError:
        return default
    return value if value >= 0 else default


# Locked claimants: rows the planner keeps fixed (preserve_finished_windows), so they are read-only in a pass.
# Old moving cap cuts left a long recording owning up to ~1,000 locked one-line windows (2026-11-26: 21
# owners, a single seed's closure 1,026-1,994 rows, median row 8 s). The locked rows may use this
# extra room. Rewritable rows keep DERIVED_LIMIT and DERIVED_BYTES.
# Off by default. Only owners listed in CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS get the allowance: the
# list holds comma-separated owner tags (sha256(uid)[:12], the `owner=` tag of the blocked log), or `*`
# for every owner. Every commit batch rereads the whole loaded closure to fence revisions, so a pass costs
# about (batches x closure) reads: 6.5k to 15k measured. The cost is bounded by the commit itself. A listed
# owner's closure past the origin bound may need at most LOCKED_MAX_BATCHES batches; otherwise it parks before
# any transaction. load() never admits more rows than those batches can hold for its sources and the lease
# (_committable_rows; other fixed writes and prepared-byte splits can still park at the cap, the backstop), and it
# reads at most LOCKED_FETCH_FACTOR x its row bound + 1 of derived documents, repeats included. The bytes allowance stays
# small (8 MiB) because stored speech is what splits batches (BATCH_ROW_BYTES).
# An empty list, or a size, the batch cap or the daily passes set to 0, is the kill switch: the origin bound
# applies to every row.
LOCKED_DERIVED_ALLOWANCE = _env_allowance('CONVERSATIONS_V3_LOCKED_DERIVED_ALLOWANCE', 2048)
LOCKED_DERIVED_BYTES = _env_allowance('CONVERSATIONS_V3_LOCKED_DERIVED_BYTES', 8 * 1024 * 1024)
LOCKED_MAX_BATCHES = _env_allowance('CONVERSATIONS_V3_LOCKED_MAX_BATCHES', 6)
LOCKED_FETCH_FACTOR = 2
# The per-owner daily budget, in allowance ATTEMPTS: every builder load of a listed owner is charged one on the
# builder lease before it reads anything, whether it then commits, hits the batch cap and retries smaller, fits
# the origin bound, is interrupted after a committed prefix, or parks. A spent day, or a charge that cannot be
# written, loads with the origin bound. The ceiling is attempts x the most one attempt can read: the charge, a load
# of at most 2 x 2,694 + 1 derived documents plus 400 sources and the seeds (on open, at most 400 seed ids, each
# read once) (about 5.9k), and a commit of up to about
# 24k reads whose batches each run at most three transactions (main's contention retry), so about 78k Firestore
# reads; 20 x 78k is about 1.6M Firestore reads per listed owner per day. Object-lake reads are separate: the load
# decodes each fetched row and source, about one lake GET per pointer row (repeats included, since the decoded memo
# holds only 32), so at most 5,388 + 400 + 2, about 5.8k; the commit preloads at most 32 per batch, 192 in all.
# About 6k lake GETs per attempt and 0.12M per owner per day, and none while rows stay inline. 0 turns it off.
LOCKED_DAILY_PASSES = _env_allowance('CONVERSATIONS_V3_LOCKED_DAILY_PASSES', 20)
LOCKED_DAY_FIELD, LOCKED_PASSES_FIELD = 'v3_locked_day', 'v3_locked_passes'
# Body runs per batch of a listed owner's builder commit past the origin bound, or with pointer rows inside it: main's
# contention retry starts at most three transactions (run_preloaded_transaction_with_contention_retry), and the commit
# preloads pointers so none replays.
LOCKED_BATCH_EXECUTIONS = 3
CLAIM_READ_CHUNK = 100


def _reuse_reconcile_snapshots(uid):
    return current_read_origin() == 'http:/v1/conversations-v3/reconcile' and lever_enabled(
        'conversation_reconcile_snapshot_reuse', uid
    )


def closure_by_claims():
    return os.getenv('CONVERSATIONS_V3_CLOSURE_BY_CLAIMS', 'on').strip().lower() != 'off'


# The backfill holds its own builder lease (and outline cache) so a running backfill never makes the
# owner's live builder busy; the two passes touch disjoint documents and both are revision-fenced.
BACKFILL_LEASE = 'backfill-builder'


def user_conversations(client, uid):
    return client.collection('users').document(uid).collection('conversations')


def merge_donors_have_tasks(uid, donor_ids, *, firestore_client=None, transaction=None):
    """Preserve standalone task links by checking the donor IDs without loading item content."""
    client = firestore_client or get_firestore_client()
    tasks = client.collection('users').document(uid).collection('action_items')
    donors = sorted(set(donor_ids))
    # Firestore allows up to 30 disjuncts in one in-filter.
    for start in range(0, len(donors), 30):
        query = (
            tasks.where(filter=FieldFilter('conversation_id', 'in', donors[start : start + 30]))
            .select(('conversation_id',))
            .limit(1)
        )
        matches = query.stream() if transaction is None else query.stream(transaction=transaction)
        if next(iter(matches), None) is not None:
            return True
    return False


def _decode_builder_candidate(uid, snapshot, *, defer_multipart, raw=None):
    if raw is None and not defer_multipart:
        return decode_row(uid, snapshot)
    data = (snapshot.to_dict() or {}) if raw is None else raw
    if defer_multipart and transcript_multipart.is_multipart(data.get('transcript_segments')):
        return decode_row(uid, snapshot, data=data, defer_multipart=True)
    if isinstance(data.get('transcript_segments'), (bytes, str)):
        return decode_row(uid, snapshot, data=data)
    return decode_row(uid, snapshot)


def hydrate_multipart_candidates(uid, existing, groups, *, claimed=()):
    """Resolve deferred rows for overlapping groups or claims that need exact line membership."""
    intervals = [
        (group['lines'][0]['start'], max(line['end'] for line in group['lines'])) for group in groups if group['lines']
    ]
    for cid, row in existing.items():
        deferred = row.get(_DEFERRED_PARTS)
        if deferred is None or (not intervals and cid not in claimed):
            continue
        start, end = row.get('started_at'), row.get('finished_at')
        cut = row.get('v3_manual_cut_at')
        if end and row.get('manual_end') and isinstance(cut, datetime):
            # A locked End can own held audio after the row's stored speech.
            end = max(end, cut)
        if cid in claimed or not start or not end or any(start <= right and left <= end for left, right in intervals):
            snapshot, deadline = deferred
            if deadline is None:
                raise Conflict('multipart_parent_read_deadline_missing')
            with transcript_multipart.use_read_deadline(deadline):
                replay = _replay_multipart_candidate(uid, row, groups) if groups and start and end else None
                full = decode_row(uid, snapshot, replay=replay)
                deadline.remaining()
            if full is None:
                raise Conflict('recording_decode_unavailable')
            existing[cid] = full


def _replay_multipart_candidate(uid, row, groups):
    """Use loaded source lines to avoid reading unchanged transcript parts."""
    start, end = row['started_at'], row['finished_at']
    sources = set(row.get('v3_recording_ids') or ())
    segments = sorted(
        (
            {
                **line['segment'],
                'start': (line['start'] - start).total_seconds(),
                'end': (line['end'] - start).total_seconds(),
            }
            for group in groups
            for line in group['lines']
            if line.get('conversation_id') in sources and start <= line['start'] <= line['end'] <= end
        ),
        key=lambda segment: segment['start'],
    )
    if not segments:
        return None
    raw = row[transcript_multipart.PRIOR_FIELD]
    if not isinstance(raw, dict) or raw.get('conversation_id') != row['id']:
        return None
    return transcript_multipart.hydrate_replay(uid, raw, row.get('data_protection_level') or 'standard', segments)


def _projection_transcript_bytes(row):
    if _DEFERRED_PARTS in row:
        manifest = transcript_multipart.Manifest.parse(row[transcript_multipart.PRIOR_FIELD])
        return sum(manifest.decoded_sizes)
    return _encoded_bytes(row.get('transcript_segments') or [])


def terminal_recording(row):
    return row.get('deleted') or row.get('discarded') or row.get('sync_merged_into') or row.get(policy.OWNER_DELETED)


def _needs_marker_read(raw, ref):
    # The flag can replace even a null queue time byte for byte. Legacy sources can lack both queue fields.
    if 'v3_pending_since' in raw or raw.get(policy.OWNER_DELETED):
        return False
    path = getattr(ref, 'path', None)
    return (
        estimate_firestore_document_bytes(raw, path if isinstance(path, str) else None)
        > FIRESTORE_MAX_DOCUMENT_BYTES - 128
    )


def recording_input(uid, snapshot, *, skip_terminal=False):
    if not snapshot.exists:
        return None
    raw = snapshot.to_dict() or {}
    if _needs_marker_read(raw, getattr(snapshot, 'reference', None)):
        # No room to persist the flag. Consult the same durable marker before decoding, even on a linked load.
        owner = snapshot.reference.parent.parent
        if _blocks_source(owner.collection('deleted_conversations').document(snapshot.id).get(), raw):
            raw[policy.OWNER_DELETED] = True
            skip_terminal = True
    if (
        not (skip_terminal and terminal_recording(raw))
        and raw.get('data_protection_level') != 'private'
        and raw.get('started_at')
    ):
        try:
            # Inline blobs are immutable. Uncompressed lists are mutated by strict sidecar reveal and
            # must stay independent from the raw snapshot used by the failure and source-fence paths.
            if isinstance(raw.get('transcript_segments'), (bytes, str)):
                row = decode_row(uid, snapshot, data=dict(raw))
            else:
                row = decode_row(uid, snapshot)
        except (
            ValueError,
            TypeError,
            FileNotFoundError,
            TranscriptBlobAbsent,
            TranscriptShredded,
            MultipartTranscriptUnreadable,
            Conflict,
        ):
            row = None
        if row is not None:
            row['_v3_fence'] = source_fence(raw)
            return row
    return {
        **raw,
        'id': snapshot.id,
        '_v3_revision': snapshot.update_time,
        '_v3_unreadable': True,
        '_v3_fence': source_fence(raw),
        collisions.FIELDS_KEY: collisions.fingerprint(raw),
    }


def speech_end(row):
    """Late text on a completed recording appends segments without moving finished_at."""
    end = row.get('finished_at') or row['started_at']
    for segment in row.get('transcript_segments') or []:
        try:
            end = max(end, row['started_at'] + timedelta(seconds=float(segment.get('end') or 0)))
        except (TypeError, ValueError):
            continue
    return end


def id_free(uid, cid, *, firestore_client=None) -> bool:
    """Whether no conversation holds the id ``cid``: none stored, deleted ones included, and no tombstone.

    Two reads at most. For a row planned under an id of its own (utils/conversations/v3/end_record.py),
    which the loaded closure does not name.
    """
    client = firestore_client or get_firestore_client()
    if user_conversations(client, uid).document(cid).get().exists:
        return False
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    return not tombstones.document(cid).get().exists


# What ``overlapping`` reads of each conversation: its time, whether it is still open, and the End that closed it.
OVERLAP_FIELDS = ('started_at', 'finished_at', 'status', 'v3_unlocked', 'deleted', 'v3_manual_cut_at')
OVERLAP_LIMIT = 32


def overlapping(uid, left, right, *, firestore_client=None) -> list[dict] | None:
    """The stored conversations whose time meets ``[left, right]``, as ``OVERLAP_FIELDS`` plus ``id``.

    One query of the shape ``load`` asks for a recording's neighbours, with no transcript read. None when
    more than ``OVERLAP_LIMIT`` rows meet the range: the answer is then not known to be complete. For
    utils/conversations/v3/end_record.py, which must judge an End against the store and not only against
    the rows its pass happened to load.
    """
    client = firestore_client or get_firestore_client()
    snapshots = list(
        user_conversations(client, uid)
        .where(filter=FieldFilter('v3_derived', '==', True))
        .where(filter=FieldFilter('finished_at', '>=', left))
        .where(filter=FieldFilter('started_at', '<=', right))
        .select(OVERLAP_FIELDS)
        .limit(OVERLAP_LIMIT + 1)
        .stream()
    )
    if len(snapshots) > OVERLAP_LIMIT:
        return None
    return [{**(doc.to_dict() or {}), 'id': doc.id} for doc in snapshots]


def has_stored_end(uid, at, *, firestore_client=None) -> bool:
    """A prior conversation already owns this End, even if its last speech was outside the neighbour window.

    A deleted owner also reserves its End, so a later pass cannot recreate it under the live-word id.
    """
    client = firestore_client or get_firestore_client()
    matches = (
        user_conversations(client, uid)
        .where(filter=FieldFilter('v3_manual_cut_at', '==', at))
        .select([])
        .limit(1)
        .stream()
    )
    return next(iter(matches), None) is not None


def adoptable(uid, ids, *, batched=False, firestore_client=None):
    """Derived rows that already own a planned id but were outside the loaded closure.

    Only live derived rows qualify: a deleted or tombstoned target keeps raising, so a rebuild can
    never resurrect a window the user deleted. Settled native tiles are returned
    so the planner can reserve their IDs without adopting their speech.
    """
    client = firestore_client or get_firestore_client()
    coll = user_conversations(client, uid)
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    found = {}
    candidates = []
    for cid, snapshot in _source_snapshots(client, coll, list(ids), batched=batched):
        raw = snapshot.to_dict() or {} if snapshot.exists else {}
        if (
            not (raw.get('v3_derived') or raw.get(policy.NATIVE_MANUAL_SETTLED))
            or raw.get('deleted')
            or raw.get('recording')
        ):
            continue
        candidates.append((cid, snapshot))
    deleted = dict(_source_snapshots(client, tombstones, [cid for cid, _ in candidates], batched=batched))
    for cid, snapshot in candidates:
        if deleted[cid].exists:
            continue
        row = decode_row(uid, snapshot)
        if row:
            found[cid] = row
    return found


def save_outline(uid, token, fingerprint, entries, *, key='builder', preview=None, extra=None, firestore_client=None):
    """Keep a paid outline even when this pass's projection commit later conflicts; ``extra`` adds row fields."""
    client = firestore_client or get_firestore_client()
    ref = leases.lease_ref(client, uid, key)

    @firestore.transactional
    def save(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get('token') != token or row.get('until', datetime.min.replace(tzinfo=timezone.utc)) <= datetime.now(
            timezone.utc
        ):
            raise Conflict('lease_lost')
        cache = json.loads(decrypt(row['outline_cache'], uid)) if row.get('outline_cache') else []
        cache = [c for c in cache if c.get('fingerprint') != fingerprint]
        cache.append({'fingerprint': fingerprint, 'entries': entries, **(preview or {}), **(extra or {})})
        cache = cache[-128:]
        encoded = encrypt(json.dumps(cache, default=str), uid)
        tx.update(
            ref,
            {
                'outline_cache': outline_cache_storage.fit(
                    uid, cache, encoded, row, f'users/{uid}/conversation_v3_leases/{key}'
                )
            },
        )

    run_preloaded_transaction_with_contention_retry(client, save)


BLOCKED_BACKOFF_MAX = timedelta(hours=1)


# Pending recordings whose closure a one-seed pass could not commit for size (SCA-2918). Seeding is the only
# thing that skips them: closures still load them, so claims are never filtered. They stay v3_pending, and the
# lease keeps naming them after the park clears, until an operator repairs the oversize document.
SIZE_QUARANTINE_FIELD = 'v3_size_quarantine'
# When each held id was set aside. A hold lapses after SIZE_QUARANTINE_HOLD: the id is seeded again, so a
# repaired recording commits and a still-oversize one is set aside again on that attempt. An id with no
# timestamp is not held.
SIZE_QUARANTINE_AT_FIELD = 'v3_size_quarantine_at'
SIZE_QUARANTINE_HOLD = timedelta(hours=24)
SIZE_QUARANTINE_MAX = 64
# Closure budgets that one pending recording can trip on every pass (#27655). Such a head joins the list above
# once HEAD_SET_ASIDE_PASSES parks, at least HEAD_SET_ASIDE_SPAN apart end to end, were pinned on it for the same
# reason: an owner nothing else unparks reaches its fifth park, the first at BLOCKED_BACKOFF_MAX, 75 minutes (5,
# 10, 20 and 40) after its first. Commits of other work restart that ladder, so the run keeps its own clock.
# target_exists and account_deletion are never set aside.
HEAD_BUDGET_REASONS = frozenset({'v3_derived_budget', 'v3_source_closure_budget'})
# ... and a planned id that holds a deletion tombstone (#27655), when the commit can name the one pending recording
# that alone feeds that new window (_deleted_head). The same run, time check and loader fence apply: a recording
# of the head's time is never planned without it, so a copy of the deleted speech cannot take another id.
HEAD_SET_ASIDE_REASONS = HEAD_BUDGET_REASONS | {'target_deleted', 'document_too_large'}
HEAD_SET_ASIDE_PASSES = 5
HEAD_SET_ASIDE_SPAN = timedelta(minutes=75)
# Heads take at most half the shared list, so they never starve an all-or-nothing size closure, and stay under
# TERMINAL_PENDING_SCAN_LIMIT, so the terminal scan always reads past them.
HEAD_SET_ASIDE_MAX = 32
# The pending recordings read to prove a head stands alone in time; more of them is not proof. Only those that
# started at most HEAD_PEERS_REACH before the head are read (oldest first: a newest-first read would need its own
# index), so an old backlog that synced late does not use the read up. One that started earlier and still runs
# into the head is not seen here; the loader's fence (_heads_met) loads the head with it.
HEAD_PEERS_LIMIT = 32
HEAD_PEERS_REACH = timedelta(hours=12)
# How far apart in time two recordings can be and still hold lines the outline matches: its duplicate rule pairs
# lines DUPLICATE_OVERLAP_SLACK apart, and a sync copy's phrase is hidden by a live one (a deleted one too) up to
# sync_repeats.WINDOW away. A receipt copy is matched only to a capture whose stored span overlaps its own
# (receipt_copy.matches), which any slack covers.
SET_ASIDE_SLACK = max(DUPLICATE_OVERLAP_SLACK, sync_repeats.WINDOW)
# The run of parks pinned on one head: {'id', 'reason', 'passes', 'since'}.
BLOCKED_HEAD_FIELD = 'v3_blocked_head'
# Why each listed id that is not a size quarantine was set aside. Those ids are skipped only while
# CONVERSATIONS_V3_HEAD_SET_ASIDE is on. A head whose hold lapsed stays listed, unheld, until it lands.
SET_ASIDE_REASON_FIELD = 'v3_set_aside_reason'
# ... or, in place of the reason, that a later load pulled the held head back in (its fence, _heads_met) and
# overflowed: the hold ended there, and the head is not set aside again while it stays owed. The time check
# reads only pending recordings, so it would call the head alone after every hold and the next pass would pull
# it straight back. Its stamp is then when it was pulled back: a recording that became pending again after that
# is a new obligation and loses the mark. A marked id is not held and takes none of HEAD_SET_ASIDE_MAX.
PULLED_BACK = 'pulled_back'
# ... or that it feeds a closed card that is full (v3/full_card). It loads whole with any recording of its time, as a
# held head does, so another copy of the same talk never gets a card without it. It takes none of HEAD_SET_ASIDE_MAX.
FULL_CARD = 'full_card'
FOREVER = datetime.max.replace(tzinfo=timezone.utc)

# Transient load mark, never stored: a held recording that a closure still loads (the open window's source, a
# claimed row's co-source). Firestore cannot grow it (#27655: the recording's own transcript fills the 1 MiB
# document), so the plan sees only the lines its claims already own, and the commit changes nothing on it but those
# claims: its other speech stays owed (v3_pending) and stays in the recording, untouched, for a later attempt.
SIZE_HELD = '_v3_size_held'
# Transient, on a SIZE_HELD recording planned with all its lines: this commit puts it on the hold list (v3/full_card).
HOLD_OWED = '_v3_hold_owed'
# Transient load mark: a recording that already waits on that list, loaded with all its lines.
HELD_WHOLE = '_v3_held_whole'
# Transient, on a finished recording whose hold the plan refused because the talk it also feeds still looks open.
HOLD_REFUSED = '_v3_hold_refused'


def full_card_rule(uid: str, *, unknown: bool = False) -> bool:
    """Whether v3/full_card applies to the owner. Temporary cohort, empty by default. Owner kodjima33, remove by
    2027-01-31. Never where cards are stored in parts, nor with the transcript size cap off. ``unknown`` is the answer
    while the membership cannot be read. For a hold's reason it is yes: the reason of a stranger's hold means nothing
    once the read works again, and a member's hold without it would give one talk two cards."""
    if not transcript_size_cap_enabled() or multipart_transcript_write_enabled(uid):
        return False
    try:
        return in_rollout_cohort(uid, V3_FULL_CARDS_COHORT)
    except RolloutCohortUnavailable:
        return unknown


def _without_full_card(uid: str, state: dict[str, Any]) -> dict[str, Any]:
    """The lease as a pass reads it. Where the rule was switched off for the owner, what it held is held as any size
    hold, by its claimed lines."""
    reasons = state.get(SET_ASIDE_REASON_FIELD) or {}
    if FULL_CARD not in reasons.values() or full_card_rule(uid, unknown=True):
        return state
    return {**state, SET_ASIDE_REASON_FIELD: {rid: why for rid, why in reasons.items() if why != FULL_CARD}}


def freeze_size_held(row):
    """Keep only the lines ``row``'s claims already own for planning; mark it held. Returns the lines left owed.

    A line is kept only when its recorded time lies within a claim span (the outline's own clock: ``started_at``
    plus the segment offsets), so every row the recording already feeds keeps its lines and never gains an
    adjacent unclaimed span. A line whose timing cannot be read is kept, as the outline would read it.
    """
    origin = row.get('started_at') or row.get('recorded_start')
    spans = [
        (c['start'], c['end'])
        for c in row.get('claims') or ()
        if isinstance(c, dict) and isinstance(c.get('start'), datetime) and isinstance(c.get('end'), datetime)
    ]
    kept, owed = [], 0
    for segment in row.get('transcript_segments') or ():
        try:
            begin = float(segment.get('start') or 0)
            start = origin + timedelta(seconds=begin)
            end = origin + timedelta(seconds=max(float(segment.get('end') or 0), begin))
            claimed = any(a <= start and end <= b for a, b in spans)
        except (AttributeError, TypeError, ValueError):
            claimed = True
        if claimed:
            kept.append(segment)
        else:
            owed += 1
    row['transcript_segments'] = kept
    row[SIZE_HELD] = True
    return owed


def _observe_backoff_owner(row, since, finish, now):
    if now - since <= timedelta(hours=2) or not isinstance(finish, datetime) or finish.tzinfo is None:
        return False
    if not timedelta(0) <= now - finish <= timedelta(days=7):
        return False
    # Persist across reason changes and commits. Two workers must share the same alert window.
    last = row.get('v3_backoff_owner_observed_at')
    return not (
        isinstance(last, datetime) and last.tzinfo is not None and timedelta(0) <= now - last < timedelta(minutes=75)
    )


def record_blocked(
    uid,
    token,
    reason,
    *,
    on_open=False,
    quarantine=(),
    full_card=False,
    head=None,
    size_head=None,
    rejected_kind=None,
    speech_finish=None,
    pulled=(),
    firestore_client=None,
):
    """Deterministic conflicts back off per owner instead of retrying through the shared queue.

    Fenced by the builder token: a stale pass must not park an owner after a successor committed.
    Direct size quarantines apply at once, all or nothing. Prune settled holds before enforcing
    SIZE_QUARANTINE_MAX. Adding a hold re-arms the early attempt for the next seed.

    A closure-budget head is eligible after five parks over 75 minutes, outside the locked-closure allowance.
    Only a derived budget can also hold a stable group contained within the head's time.
    A deleted target can hold a group of completed overlapping peers.
    Only a proven oversize dependency (``size_head``) can start a size run, never a bare size error.
    Holds pulled back into another failing closure end here (PULLED_BACK).
    ``full_card``: the quarantine feeds a full closed card (v3/full_card), so it is held as that rule holds it.
    Returns when the first park since the last commit was, or None when a stale pass parked nothing.
    """
    client = firestore_client or get_firestore_client()
    ref = leases.lease_ref(client, uid, 'builder')
    if reason == 'document_too_large':
        head = size_head if not (on_open or quarantine) else None
    heading = head is not None and reason in HEAD_SET_ASIDE_REASONS and head_set_aside_filters()
    exempt = heading and reason in HEAD_BUDGET_REASONS and locked_closure_owner(uid)
    heading = heading and not exempt
    # Pruning only runs while live seeding skips held ids (the switch and bounded pending on): otherwise
    # the park is today's exactly, with no extra read and no list change.
    pulling = bool(pulled) and reason in HEAD_SET_ASIDE_REASONS and head_set_aside_filters()
    pruning = heading or pulling or (reason == 'document_too_large' and size_quarantine_filters())
    settled, before, owed = _settled_quarantine(client, uid, ref) if pruning else (frozenset(), {}, {})
    stopped_since = None
    observed_owner = False
    observation: dict[str, str] = {}
    # The head's own time is read only on a park that could set it aside (the lease as just read says so).
    due = heading and _head_due(before, head, reason, datetime.now(timezone.utc))
    extend = due and reason in HEAD_BUDGET_REASONS and extend_budget_group(uid)
    revisions = {} if reason == 'v3_derived_budget' or extend else None
    if due:
        verdict, pended, peers = _head_check(
            client, uid, head, strict=reason == 'document_too_large', revisions=revisions, extend=extend
        )
    else:
        verdict, pended, peers = None, None, ()

    @firestore.transactional
    def park(tx):
        nonlocal stopped_since, observed_owner
        observed_owner = False
        observation.clear()
        row = ref.get(transaction=tx).to_dict() or {}
        now = datetime.now(timezone.utc)
        if row.get('token') != token or row.get('until', datetime.min.replace(tzinfo=timezone.utc)) <= now:
            return False
        count = int(row.get('v3_blocked_count') or 0) + 1
        delay = min(BLOCKED_BACKOFF_MAX, timedelta(minutes=5) * (2 ** min(count - 1, 6)))
        # A run of parks from before the field starts here too, and so does one whose stored start is no usable time.
        stored_since = row.get('v3_blocked_since')
        usable = count > 1 and isinstance(stored_since, datetime) and stored_since.tzinfo is not None
        stopped_since = stored_since if usable else now
        update = {
            'v3_blocked_count': count,
            'v3_blocked_since': stopped_since,
            'v3_blocked_reason': reason,
            'v3_backoff_until': now + delay,
            'v3_unlocked_paging_attempted': (
                bool(row.get('v3_unlocked_paging_attempted'))
                or (not on_open and bounded_pending_enabled() and bool(row.get('unlocked_ids')))
            ),
            'v3_bounded_pending_attempted': (
                bool(row.get('v3_bounded_pending_attempted')) if on_open else bounded_pending_enabled()
            ),
        }
        stored = list(row.get(SIZE_QUARANTINE_FIELD) or [])
        stamps = dict(row.get(SIZE_QUARANTINE_AT_FIELD) or {})
        reasons = dict(row.get(SET_ASIDE_REASON_FIELD) or {})
        live = _held_ids(row, now) if pruning else frozenset(stored)
        # A pull-back mark from before the recording last became pending leaves the list like a settled id.
        gone = settled | {
            rid
            for rid, why in reasons.items()
            if why == PULLED_BACK
            and isinstance(owed.get(rid), datetime)
            and isinstance(stamps.get(rid), datetime)
            and owed[rid] > stamps[rid]
        }
        # Lapsed holds leave the list with settled ids: a lapsed id is being re-attempted, not held.
        held = [rid for rid in stored if rid not in gone and rid in live]
        # A lapsed head stays listed, unheld: failing the same way sets it aside again, whatever parked meanwhile.
        listable = {rid for rid in stored if reasons.get(rid, FULL_CARD) != FULL_CARD}
        lapsed = [rid for rid in stored if rid in listable and rid not in gone and rid not in live]
        lapsed = lapsed if pruning and head_set_aside_enabled() else []
        outcome, added = None, [rid for rid in dict.fromkeys(quarantine) if rid not in held]
        ripe = False
        # Heads this park's load pulled back in (held then, perhaps lapsed since): released, and kept on the list
        # as not to be set aside again.
        release = {'document_too_large'} if reason == 'document_too_large' else {*HEAD_SET_ASIDE_REASONS, FULL_CARD}
        back = [rid for rid in (*held, *lapsed) if pulling and rid in pulled and reasons.get(rid) in release]
        for rid in back:
            stamps[rid] = now
            reasons[rid] = PULLED_BACK
        if back:
            outcome = PULLED_BACK
        elif heading:
            passes, since = _head_run(row, head, reason, now)
            relisted = head in lapsed and reasons.get(head) == reason
            began = stamps.get(head) if relisted else since
            if isinstance(pended, datetime) and isinstance(began, datetime) and pended > began:
                # The recording landed and became pending again since: that evidence was about another obligation.
                relisted, passes, since = False, 1, now
                lapsed = [rid for rid in lapsed if rid != head]
            ripe = relisted or (passes >= HEAD_SET_ASIDE_PASSES and now - since >= HEAD_SET_ASIDE_SPAN)
            ripe = ripe and reasons.get(head) != PULLED_BACK
            # Skipping just the head would immediately pull it back through _heads_met.
            group = verdict == 'overlap' and bool(peers) and (reason == 'target_deleted' or bool(revisions))
            added = [head, *peers] if group else [head]
            others = [rid for rid in (*held, *lapsed) if rid not in added]
            heads = sum(reasons.get(rid) in HEAD_SET_ASIDE_REASONS for rid in others)
            if ripe and (verdict == 'alone' or group):
                room = len(others) + len(added) <= SIZE_QUARANTINE_MAX and heads + len(added) <= HEAD_SET_ASIDE_MAX
                if group and any(rid in stored and reasons.get(rid) != reason for rid in added):
                    outcome = 'overlap'
                elif (
                    group
                    and revisions
                    and room
                    and (any(rid in held for rid in added) or not _budget_group_current(client, uid, tx, revisions))
                ):
                    # Never renew another live hold, or rely on the pre-transaction scan after a late edit.
                    outcome = 'unproven'
                else:
                    outcome = 'set_aside' if room else 'full'
            elif ripe:
                outcome = verdict
            run = {'id': head, 'reason': reason, 'passes': passes, 'since': since}
            update[BLOCKED_HEAD_FIELD] = None if outcome == 'set_aside' else run
        elif added and pruning:  # Only set aside what live seeding will actually skip.
            outcome = 'set_aside' if len({*held, *lapsed, *added}) <= SIZE_QUARANTINE_MAX else 'full'
        if not on_open:
            if reason != 'account_deletion' and _observe_backoff_owner(row, stopped_since, speech_finish, now):
                update['v3_backoff_owner_observed_at'] = now
                observed_owner = True
            decision = outcome
            if not decision:
                if head and reasons.get(head) == PULLED_BACK:
                    decision = PULLED_BACK
                elif quarantine and not added:
                    decision = 'already_held'
                elif quarantine and not pruning:
                    decision = 'filter_disabled'
                elif exempt:
                    decision = 'locked_closure_exemption'
                elif heading:
                    decision = 'unproven' if ripe else 'immature'
                else:
                    decision = 'no_attribution'
            update['v3_park_decision'] = decision
            update['v3_park_decided_at'] = now
            kind = None
            if reason == 'request_too_large':
                kind = 'request_too_large'
            elif reason == 'document_too_large':
                kind = (
                    rejected_kind if rejected_kind in ('source', 'derived_card', 'indirect_dependency') else 'unknown'
                )
            update['v3_park_rejected_kind'] = kind
            observation.update(decision=decision, rejected_kind=kind or 'none')
        added = added if outcome == 'set_aside' else []
        listed = [*(rid for rid in stored if rid in (*held, *lapsed) and rid not in added), *added]
        if added:
            # The backlog outside the set-aside closure is not blocked: run the next seed without the backoff.
            update['v3_bounded_pending_attempted'] = False
            if reason not in BOUNDED_RETRY_REASONS:
                # target_deleted has no early attempt to re-arm: the next seed is simply due.
                update['v3_backoff_until'] = now
        if listed != stored or added or back:
            # A re-quarantined lapsed id starts a fresh hold.
            update[SIZE_QUARANTINE_FIELD] = listed
            update[SIZE_QUARANTINE_AT_FIELD] = {
                rid: now if rid in added else stamps[rid] for rid in listed if rid in added or rid in stamps
            }
            why = dict.fromkeys(added if heading else (), reason)
            if full_card:
                # One just pulled back does not fit with everything of its time: only its claimed lines load.
                why = {rid: FULL_CARD for rid in added if reasons.get(rid) != PULLED_BACK}
            if reasons or heading or why:
                kept = {rid: reasons[rid] for rid in listed if rid in reasons and rid not in added}
                update[SET_ASIDE_REASON_FIELD] = {**kept, **why}
        if added and quarantine and reason == 'document_too_large':
            from database.processing_attention import record_size_quarantine

            record_size_quarantine(tx, ref.parent.parent, added, now)
        tx.update(ref, update)
        return outcome or True

    result = run_preloaded_transaction_with_contention_retry(client, park)
    if result and observed_owner:
        metrics.safe_metric(lambda: metrics.BACKOFF_OWNERS.labels(reason).inc())
    if result and observation:
        metrics.safe_metric(lambda: metrics.PARK_DECISIONS.labels(**observation).inc())
    if isinstance(result, str):
        # Count indirect holds separately. Only direct size quarantine proves the recording itself is full.
        kind = 'oversize_dependency' if reason == 'document_too_large' and (heading or pulling) else reason
        metrics.safe_metric(lambda: metrics.SET_ASIDE.labels(kind, result).inc())
    if result in ('set_aside', 'full'):
        # The builder stops retrying these obligations and carries on with the rest: a degraded mode, and it
        # outlives the park (a later commit clears the park, not the set-aside). A full list is exhausted: the
        # owner is back to head-of-line backoff until repair.
        if not heading:
            label = 'size_quarantined' if result == 'set_aside' else 'size_quarantine_full'
            metrics.safe_metric(lambda: metrics.RECONCILES.labels(label).inc())
        record_fallback(
            component='conversations_v3',
            from_mode='pending_retry',
            to_mode='head_set_aside' if heading else 'size_quarantine',
            reason={
                'target_deleted': 'deleted_target',
                'document_too_large': 'document_size_limit',
            }.get(reason, 'closure_budget'),
            outcome='degraded' if result == 'set_aside' else 'exhausted',
            log=logger,
        )
    return stopped_since if result else None


def _speech_span(row) -> tuple[datetime, datetime] | None:
    """A readable recording's (start, end of speech), open-ended while it is still recording; None when unknown."""
    if not row or row.get('_v3_unreadable') or not isinstance(row.get('started_at'), datetime):
        return None
    if row.get('status') != 'completed':
        return row['started_at'], FOREVER
    end = speech_end(row)
    for segment in row.get('transcript_segments') or []:
        try:  # The outline ends a line at the later of its start and end (outline.stretches).
            end = max(end, row['started_at'] + timedelta(seconds=float(segment.get('start') or 0)))
        except (TypeError, ValueError):
            continue
    return row['started_at'], end


def _spans_meet(left, right):
    """Whether two recordings can hold lines the outline matches to each other (SET_ASIDE_SLACK)."""
    return left[0] - SET_ASIDE_SLACK <= right[1] and left[1] >= right[0] - SET_ASIDE_SLACK


def _pending_started_between(coll, left, right, limit):
    pending = coll.where(filter=FieldFilter('v3_pending', '==', True))
    window = pending.where(filter=FieldFilter('started_at', '>=', left))
    return window.where(filter=FieldFilter('started_at', '<=', right)).order_by('started_at').limit(limit)


def _head_run(row, head, reason, now):
    """The run of parks pinned on ``head`` for ``reason``, this park included: (passes, when the first was)."""
    seen = row.get(BLOCKED_HEAD_FIELD) or {}
    same = seen.get('id') == head and seen.get('reason') == reason and isinstance(seen.get('since'), datetime)
    return min((int(seen.get('passes') or 0) if same else 0) + 1, HEAD_SET_ASIDE_PASSES), seen['since'] if same else now


def _head_due(row, head, reason, now):
    """Whether this park could set ``head`` aside: its run is long enough, or it was set aside before for the same
    reason. The parks before that never read the head's time, and neither does a head a load pulled back in."""
    passes, since = _head_run(row, head, reason, now)
    listed = (row.get(SET_ASIDE_REASON_FIELD) or {}).get(head)
    if listed == PULLED_BACK:
        return False
    return listed == reason or (passes >= HEAD_SET_ASIDE_PASSES and now - since >= HEAD_SET_ASIDE_SPAN)


def _budget_group_current(client, uid, tx, revisions):
    """One masked BatchGet of at most HEAD_SET_ASIDE_MAX sources. Fence edits until the lease write."""
    coll = user_conversations(client, uid)
    refs = [coll.document(rid) for rid in revisions]
    docs = client.get_all(refs, field_paths=['v3_pending'], transaction=tx)
    return {
        d.id: d.update_time for d in docs if d.exists and (d.to_dict() or {}).get('v3_pending') is True
    } == revisions


def _head_check(client, uid, head, *, strict=False, revisions=None, extend=False):
    """Return the verdict, pending timestamp and ids of completed overlapping peers.

    Deleted targets take completed overlaps. Budget groups require a complete, stable set of pending
    peers. By default each fits inside the head. The loader still fences every held id.
    """
    pended = None
    try:
        coll = user_conversations(client, uid)
        snapshot = coll.document(head).get()
        pended = (snapshot.to_dict() or {}).get('v3_pending_since') if snapshot.exists else None
        source = recording_input(uid, snapshot, skip_terminal=strict)
        if strict and not (source and source.get('v3_pending') and isinstance(pended, datetime)):
            return 'unproven', pended, ()
        span = _speech_span(source)
        if span is None or span[1] == FOREVER:
            return 'unproven', pended, ()
        right = span[1] + SET_ASIDE_SLACK + (HEAD_PEERS_REACH if extend else timedelta())
        window = _pending_started_between(coll, span[0] - HEAD_PEERS_REACH, right, HEAD_PEERS_LIMIT + 2)
        peers = list(window.stream())
        overlaps = []
        truncated = not extend and len(peers) > HEAD_PEERS_LIMIT + 1
        cutoff = datetime.now(timezone.utc) - HEAD_SET_ASIDE_SPAN
        complete = revisions is not None and stable_budget_member(
            source, getattr(snapshot, 'update_time', None), cutoff
        )
        for index, doc in enumerate(peers):
            if extend:
                # Ascending starts let us close the union at the first gap. Even a full page
                # proves that gap if its final (overflow) document starts beyond it.
                if (doc.to_dict() or {})['started_at'] > span[1] + SET_ASIDE_SLACK:
                    break
                if index > HEAD_PEERS_LIMIT:
                    return 'unproven', pended, ()
            if doc.id == head:
                if revisions is not None and complete and doc.update_time == snapshot.update_time:
                    revisions[head] = doc.update_time
                continue
            peer = recording_input(uid, doc, skip_terminal=True)
            other = _speech_span(peer)
            if strict and other is None:
                return 'unproven', pended, ()
            if other is None and not terminal_recording(doc.to_dict() or {}):
                complete = False
            # A terminal or unreadable peer is never placed; one that becomes readable is checked when loaded.
            if other is not None and not terminal_recording(doc.to_dict() or {}) and _spans_meet(span, other):
                if truncated or other[1] == FOREVER:
                    return 'overlap', pended, ()
                overlaps.append(doc.id)
                # Never extend left into an already scanned interval or beyond the bounded read.
                # A claimed peer has its own closure and cannot join this group.
                if extend and other[1] > span[1]:
                    if other[1] + SET_ASIDE_SLACK > right:
                        return 'unproven', pended, ()
                    span = span[0], other[1]
                if (
                    revisions is not None
                    and complete
                    and peer is not None
                    and span[0] <= other[0] <= other[1] <= span[1]
                    and not peer.get('claims')
                    and stable_budget_member(peer, doc.update_time, cutoff)
                ):
                    revisions[doc.id] = doc.update_time
        if overlaps:
            if revisions is not None and not (complete and set(revisions) == {head, *overlaps}):
                return 'overlap', pended, ()
            return 'overlap', pended, tuple(overlaps)
        if truncated or (extend and not (complete and revisions and head in revisions)):
            return 'unproven', pended, ()
        return 'alone', pended, ()
    except Exception as error:
        logger.warning('event=v3_head_set_aside_peers outcome=error exception_type=%s', type(error).__name__)
        return 'unproven', pended, ()


def _held_head_spans(client, uid, coll, state, held, page):
    """The time of each held set-aside head that is still pending (id -> span, None when unknown): one batched
    read of the heads, once per load ladder (kept on its page), and none when no head is held."""
    heads = sorted(held & (state.get(SET_ASIDE_REASON_FIELD) or {}).keys())
    if not heads:
        return {}
    if page.head_spans is None:
        page.head_spans = {
            snapshot.id: _speech_span(recording_input(uid, snapshot))
            for snapshot in client.get_all([coll.document(rid) for rid in heads])
            if snapshot.exists and (snapshot.to_dict() or {}).get('v3_pending') is True
        }
    return page.head_spans


def _heads_met(client, uid, coll, state, held, rows, page):
    """The held set-aside heads whose time one of the loaded recordings ``rows`` meets (_spans_meet), or whose
    time is unknown. The loader loads such a head with them, as it did before the head was set aside: whatever
    the pass plans, it never plans a recording of the head's time without the head."""
    spans = [span for span in map(_speech_span, rows) if span is not None] if held else []
    if not spans:
        return set()
    return {
        rid
        for rid, span in _held_head_spans(client, uid, coll, state, held, page).items()
        if rid in held and (span is None or any(_spans_meet(span, other) for other in spans))
    }


def _settled_quarantine(client, uid, ref):
    """Held quarantine ids that are no longer v3_pending (landed, deleted or repaired): one field read each.

    Also returns the lease row it read and when each id still pending became so. Best effort: a failed read keeps
    every held id and gives an empty row, so the park transaction still records its backoff.
    """
    try:
        row = ref.get().to_dict() or {}
        held = frozenset(row.get(SIZE_QUARANTINE_FIELD) or ())
        owed = _pending_since(client, uid, held)
        return held - owed.keys(), row, owed
    except Exception as error:
        logger.warning('event=v3_size_quarantine_prune outcome=error exception_type=%s', type(error).__name__)
        record_fallback(
            component='conversations_v3',
            from_mode='size_quarantine_prune',
            to_mode='keep_held',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return frozenset(), {}, {}


def _pending_since(client, uid, ids):
    """The ids among ``ids`` whose recording is still v3_pending, with when each became so: one field-masked
    BatchGet, none when empty."""
    if not ids:
        return {}
    coll = user_conversations(client, uid)
    refs = [coll.document(rid) for rid in sorted(ids)]
    snapshots = client.get_all(refs, field_paths=['v3_pending', 'v3_pending_since'])
    rows = {s.id: s.to_dict() or {} for s in snapshots if s.exists}
    return {rid: row.get('v3_pending_since') for rid, row in rows.items() if row.get('v3_pending') is True}


def _still_pending(client, uid, ids):
    return frozenset(_pending_since(client, uid, ids))


def held_quarantine(uid, *, firestore_client=None):
    """The readback's work-quarantined set for one owner: ids inside their hold that are still pending.

    This is what live seeding actually skips. A repaired recording that landed leaves it at once, without
    another size park, though the lease list keeps naming it until the next prune or its hold lapses.
    """
    if not size_quarantine_filters():
        return frozenset()
    client = firestore_client or get_firestore_client()
    row = leases.lease_ref(client, uid, 'builder').get().to_dict() or {}
    return _still_pending(client, uid, _held_ids(row, datetime.now(timezone.utc)))


def _held_ids(row, now):
    """The lease's quarantined ids whose hold has not lapsed (SIZE_QUARANTINE_HOLD since they were set aside)."""
    stamps = row.get(SIZE_QUARANTINE_AT_FIELD) or {}
    # An id set aside as a head is held only while that switch is on; the size ones follow their own. One a load
    # pulled back in is never held.
    reasons = row.get(SET_ASIDE_REASON_FIELD) or {}
    released = {rid for rid, why in reasons.items() if why == PULLED_BACK} if head_set_aside_enabled() else reasons
    return frozenset(
        rid
        for rid in row.get(SIZE_QUARANTINE_FIELD) or ()
        if isinstance(stamps.get(rid), datetime) and now - stamps[rid] < SIZE_QUARANTINE_HOLD and rid not in released
    )


def _hold_owed(lease, fresh, now):
    """The lease fields that hold ``fresh`` (FULL_CARD) from this commit on; a list without room parks the owner."""
    reasons, stamps = lease.get(SET_ASIDE_REASON_FIELD) or {}, lease.get(SIZE_QUARANTINE_AT_FIELD) or {}
    live = _held_ids(lease, now)
    # As on a park: a lapsed size hold leaves the list, a lapsed head keeps its evidence.
    lapsed_heads = {r for r, why in reasons.items() if why != FULL_CARD}
    kept = [r for r in lease.get(SIZE_QUARANTINE_FIELD) or () if r not in fresh and (r in live or r in lapsed_heads)]
    if len(kept) + len(fresh) > SIZE_QUARANTINE_MAX:
        raise Conflict('document_too_large')
    # As on a park: one just pulled back does not fit with everything of its time, so it is held without the reason.
    whole = [r for r in fresh if reasons.get(r) != PULLED_BACK]
    return {
        SIZE_QUARANTINE_FIELD: [*kept, *fresh],
        SIZE_QUARANTINE_AT_FIELD: {**{r: stamps[r] for r in kept if r in stamps}, **dict.fromkeys(fresh, now)},
        SET_ASIDE_REASON_FIELD: {**{r: reasons[r] for r in kept if r in reasons}, **dict.fromkeys(whole, FULL_CARD)},
    }


def size_quarantined(uid, *, firestore_client=None):
    """Recordings held for size on the owner's builder lease, empty unless live seeding skips them."""
    if not size_quarantine_filters():
        return frozenset()
    client = firestore_client or get_firestore_client()
    row = leases.lease_ref(client, uid, 'builder').get().to_dict() or {}
    return _held_ids(row, datetime.now(timezone.utc))


BOUNDED_RETRY_REASONS = frozenset({'v3_derived_budget', 'v3_source_closure_budget', 'document_too_large'})


class LockedBatchCap(Conflict):
    """A locked-claimant closure needs more commit batches than LOCKED_MAX_BATCHES (reason v3_derived_budget).

    Raised before any transaction. The builder retries down its load ladder (pending and unlocked seeds,
    service.SEED_CEILINGS) before parking, as it does for a load-time overflow: eight seeds can fit the load
    allowance and still need too many batches when one seed would commit."""


def mark_bounded_attempt(uid, token, *, firestore_client=None):
    """Spend a legacy park's one early attempt under the acquired builder lease, before any paid work.

    A transient failure in that attempt (a provider error Cloud Tasks retries) must not reopen the bypass.
    """
    client = firestore_client or get_firestore_client()
    ref = leases.lease_ref(client, uid, 'builder')

    @firestore.transactional
    def mark(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get('token') == token and _early_bounded_retry(row, row.get('v3_blocked_reason')):
            updates = {'v3_bounded_pending_attempted': True}
            if row.get('unlocked_ids'):
                updates['v3_unlocked_paging_attempted'] = True
            tx.update(ref, updates)

    run_preloaded_transaction_with_contention_retry(client, mark)


def backoff_until(uid, *, firestore_client=None):
    return backoff_state(uid, firestore_client=firestore_client)[0]


def _early_bounded_retry(row, reason):
    return not row.get('v3_bounded_pending_attempted') or (
        reason == 'v3_derived_budget' and row.get('unlocked_ids') and not row.get('v3_unlocked_paging_attempted')
    )


def backoff_state(uid, *, firestore_client=None):
    """(v3_backoff_until, v3_blocked_reason) from the owner's builder lease doc."""
    client = firestore_client or get_firestore_client()
    return backoff_of(leases.lease_ref(client, uid, 'builder').get().to_dict() or {})


def backoff_of(row):
    """``backoff_state`` for a builder lease document the caller already holds."""
    reason = row.get('v3_blocked_reason')
    if bounded_pending_enabled() and reason in BOUNDED_RETRY_REASONS and _early_bounded_retry(row, reason):
        return None, reason
    return row.get('v3_backoff_until'), reason


TERMINAL_PENDING_SCAN_LIMIT = 50
TERMINAL_PENDING_CLEAR = {'v3_pending': False, 'v3_pending_since': None}


def _direct_documents(row):
    """A derived row and the sources it names directly."""
    pieces = (p.get('recording_id') for p in row.get('recording_pieces') or () if p.get('recording_id'))
    return frozenset({row['id'], *(row.get('v3_recording_ids') or ()), *pieces})


def _record_neighbour(neighbours, asked, row):
    """Charge a time-queried row to each recording whose own window it overlaps (all of them if undated)."""
    start, end = row.get('started_at'), row.get('finished_at')
    dated = isinstance(start, datetime) and isinstance(end, datetime)
    for rid, left, right in asked:
        if not dated or (end >= left and start <= right):
            neighbours[rid] = neighbours.get(rid, frozenset()) | {row['id']}


def _oldest_pending(coll, limit):
    return coll.where(filter=FieldFilter('v3_pending', '==', True)).order_by('v3_pending_since').limit(limit)


class PendingPage:
    """The pending recording rows the terminal scan read, less the markers it cleared, oldest first.

    ``complete`` says the scan saw every pending row (it came back short of its limit). ``load`` seeds from
    this page instead of asking the same question again when the page provably holds the rows that query
    would return (``first``)."""

    def __init__(self, snapshots, complete):
        self.snapshots, self.complete = snapshots, complete

    def first(self, count):
        return self.snapshots[:count] if self.complete or len(self.snapshots) >= count else None


def clear_terminal_pending(uid, token, *, lease_row=None, firestore_client=None):
    """Clear terminal markers and return the page limit to use for the remaining backlog.

    ``lease_row`` (experiment lean_builder_pass) is the lease document the pass's own claim just wrote. With
    it the answer is ``(page limit, PendingPage)``, the pending page this scan read. And with no terminal
    marker on that page there is nothing to clear, so the fenced transaction (a read of the lease and of the
    deletion marker) is not run: the limit comes from ``lease_row``, and the projection commit still checks
    the lease and the deletion marker in its own transaction before it writes."""
    client = firestore_client or get_firestore_client()
    if account_deletion_blocks_user_work(uid):
        raise Conflict('account_deletion')
    coll = user_conversations(client, uid)
    page = list(_oldest_pending(coll, TERMINAL_PENDING_SCAN_LIMIT).stream())
    candidates = {doc.id: doc.update_time for doc in page if _is_discarded_or_deleted(doc.to_dict() or {})}
    complete = len(page) < TERMINAL_PENDING_SCAN_LIMIT
    if lease_row is not None and not candidates:
        remembered = lease_row.get('v3_bounded_pending_limit')
        return (remembered if remembered in (1, 8) and len(page) >= remembered else None), PendingPage(page, complete)
    cleared: set[str] = set()
    held = leases.lease_ref(client, uid, 'builder')
    deletion_ref = account_deletion_document(uid, firestore_client=client)

    @firestore.transactional
    def clear(tx):
        lease = held.get(transaction=tx).to_dict() or {}
        if lease.get('token') != token or not lease.get('until') or lease['until'] <= datetime.now(timezone.utc):
            raise Conflict('lease_lost')
        deletion = deletion_ref.get(transaction=tx)
        if account_deletion_marker_blocks_access(
            marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
        ):
            raise Conflict('account_deletion')

        matching = []
        for rid, revision in candidates.items():
            ref = coll.document(rid)
            snapshot = ref.get(transaction=tx)
            row = snapshot.to_dict() or {}
            if (
                snapshot.exists
                and snapshot.update_time == revision
                and row.get('v3_pending') is True
                and _is_discarded_or_deleted(row)
            ):
                matching.append(ref)
        for ref in matching:
            tx.update(ref, TERMINAL_PENDING_CLEAR)
        # Reset on every attempt: only the attempt that commits says which markers went.
        cleared.clear()
        cleared.update(ref.id for ref in matching)
        remembered = lease.get('v3_bounded_pending_limit')
        # When the smaller page would already include the whole backlog, try the full page.
        # Only the final projection commit can clear the saved limit.
        return remembered if remembered in (1, 8) and len(page) - len(matching) >= remembered else None

    remembered = run_preloaded_transaction_with_contention_retry(client, clear)
    if lease_row is None:
        return remembered
    return remembered, PendingPage([doc for doc in page if doc.id not in cleared], complete)


def _is_discarded_or_deleted(row):
    return row.get('recording') and (row.get('discarded') or row.get('deleted') or row.get(policy.OWNER_DELETED))


def locked_closure_owner(uid):
    """The owner is on the locked-claimant allowlist (read per pass, so an env edit applies on the next one)."""
    listed = {tag.strip().lower() for tag in os.getenv('CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS', '').split(',')}
    listed.discard('')
    return '*' in listed or hashlib.sha256(str(uid).encode()).hexdigest()[:12] in listed


def _locked_passes_today(lease, now=None):
    day = (now or datetime.now(timezone.utc)).date().isoformat()
    return int(lease.get(LOCKED_PASSES_FIELD) or 0) if lease.get(LOCKED_DAY_FIELD) == day else 0


def _charge_locked_attempt(client, uid, token, now=None):
    """Charge one allowance attempt to the owner's UTC day under the caller's own builder lease, before the load reads.

    ``token`` is the lease token of the pass doing the load. Only that exact live lease is charged: a stale pass, or
    a load without a token, gets today's bound and charges nothing.

    Attempts, not commits (Release FIX-FIRST and panel F2 on #26443): every builder load of a listed owner spends
    one, so the daily cap bounds capped retries, interrupted commits and smaller pages alike. The day's count is
    checked inside the transaction. False, today's bound, when the lease is not held, the day is spent, or the charge
    cannot be written: the charge never becomes a failure of its own."""
    ref = leases.lease_ref(client, uid, 'builder')

    @firestore.transactional
    def charge(tx):
        lease = ref.get(transaction=tx).to_dict() or {}
        at = now or datetime.now(timezone.utc)
        if not token or lease.get('token') != token or not lease.get('until') or lease['until'] <= at:
            return False
        used = _locked_passes_today(lease, at)
        if used >= LOCKED_DAILY_PASSES:
            return False
        tx.update(ref, {LOCKED_DAY_FIELD: at.date().isoformat(), LOCKED_PASSES_FIELD: used + 1})
        return True

    try:
        charged = bool(run_preloaded_transaction_with_contention_retry(client, charge))
    except Exception as error:
        metrics.safe_metric(
            lambda: logger.warning(
                'event=v3_locked_closure_charge outcome=failed exception_type=%s', type(error).__name__
            )
        )
        # The shared fallback telemetry (backend/AGENTS.md): the pass loads with the origin bound. No uid or tag.
        record_fallback(
            component='conversations_v3',
            from_mode='locked_closure_allowance',
            to_mode='origin_bound',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
    if not charged:
        metrics.safe_metric(lambda: logger.info('event=v3_locked_closure_charge outcome=refused'))
    return charged


def _locked_allowance(uid, *, key='builder'):
    """(rows, bytes) the closure may add for locked claimants; (0, 0) off the allowlist, when switched off, or for
    any pass but a builder pass. Builder passes only, so the batch cap and the daily cap apply wherever the
    allowance does: derive and re-derive keep their own partition bounds, and a heavy derive is planned as its own
    run. load() also needs the attempt charged (_charge_locked_attempt) before it uses these sizes."""
    if key != 'builder':
        return 0, 0
    if not (LOCKED_DERIVED_ALLOWANCE and LOCKED_DERIVED_BYTES and LOCKED_MAX_BATCHES and LOCKED_DAILY_PASSES):
        return 0, 0
    if not locked_closure_owner(uid):
        return 0, 0
    return LOCKED_DERIVED_ALLOWANCE, LOCKED_DERIVED_BYTES


def _committable_rows(sources):
    """The most planned rows LOCKED_MAX_BATCHES batches can commit with this many loaded sources.

    partition_rows gives each batch BATCH_MAX_WRITES - fixed_writes rows, and fixed_writes is at least one write per
    loaded source plus the lease. A loaded row takes a batch slot whether or not its write is skipped.
    This is an upper bound only. The rest of fixed_writes (removals, absorption redirects of up to 16 writes, retire,
    retired, settle) and the byte and pointer splits on prepared rows are not known at load time, so such a closure
    can still need more batches. commit_projection's LockedBatchCap stays the backstop and parks it before any
    transaction.
    """
    return LOCKED_MAX_BATCHES * max(1, BATCH_MAX_WRITES - sources - 1)


def _preload_batch_pointers(uid, batch_prepared):
    """Load a locked-closure batch's transcript pointers before its transaction (lake reads only: no Firestore read,
    no upload), so the privacy filter inside never replays the body to load one. A batch holds at most
    MAX_PRELOAD_DOCUMENTS pointers, which the memo holds; it starts fresh so none is evicted. A failed load releases
    the plaintext it already decoded before the error propagates."""
    transcript_pointer.clear_memo()
    try:
        for row in batch_prepared:
            if isinstance(row.get('transcript_segments'), dict):
                transcript_pointer.preload_pointer(uid, row['transcript_segments'])
    except BaseException:
        transcript_pointer.clear_memo()
        raise


def _past_origin_bound(uid, existing, *, key='builder'):
    """The closure used the locked-claimant allowance: a listed owner past DERIVED_LIMIT or DERIVED_BYTES."""
    if _locked_allowance(uid, key=key) == (0, 0):
        return False
    if len(existing) > DERIVED_LIMIT:
        return True
    return sum(_projection_transcript_bytes(row) for row in existing.values()) > DERIVED_BYTES


def locked_claimant(row):
    """A row whose boundaries this pass cannot move: preserve_finished_windows's base predicate.

    Under custom timing (protect_provisional) the planner also protects provisional v3_unlocked rows that several
    overlap one planned window. That set depends on the planned windows, which do not exist at load time, so load
    counts those rows as rewritable. The effect is only under-admission (they stay inside DERIVED_LIMIT), never
    over-admission."""
    return bool(
        row.get('status') != 'in_progress'
        and not row.get('v3_unlocked')
        and row.get('started_at')
        and row.get('finished_at')
        and not (row.get('v3_refined') and row.get('v3_claims_transferred_to'))
    )


def _select_unlocked(state, existing, limit, page):
    ids = sorted(set(state.get('unlocked_ids') or ()) - existing.keys())
    if page is None:
        if len(ids) > DERIVED_LIMIT:
            raise Conflict('v3_derived_budget')
        return ids
    # Rotate even when a visited preview stays unlocked, so it cannot hide later obligations.
    offset = bisect_right(ids, state.get('v3_unlocked_cursor') or '')
    ordered = ids[offset:] + ids[:offset]
    return ordered[: min(limit, DERIVED_LIMIT)]


# The held-sibling lookup reads SIBLING_PAGE pending capture-index documents at a time, against the pass's
# SiblingReads allowance (a query counts one read even when it returns nothing), each query within
# SIBLING_QUERY_SECONDS.
SIBLING_PAGE = 16
SIBLING_QUERY_SECONDS = 3.0


def _hold_for_pending_siblings(
    coll,
    recordings,
    unreadable,
    *,
    quarantined,
    budget,
    now,
    silence_gap,
    lock_delay,
    margin,
    skip_terminal,
    by_window=False,
):
    """Keep a held device-sync file waiting while a pending sibling of its talk sits off the page.

    Pending order is ``v3_pending_since``, not capture order: on a full page, a held sync file's neighbouring file
    of the same talk can sit off the page, and its stretch would settle without it. Seeds are unplaced device-sync
    files with a known device whose old speech landed within the sync wait, or that store a settlement deadline.
    Each cluster reads pending captures that start within ``margin`` of its capture span (never ``finished_at``,
    which can be a late upload's arrival), on the existing ``conversations_v3_pending_capture_continuation`` index.
    Only one of its device's captures found there that the span reaches within the silence gap marks the cluster's
    seeds UNLOADED_PENDING_SIBLING, so the stretch waits (bounded by ``policy.TRANSCRIPT_WAIT``) until both share a
    page. A lookup that cannot finish (the pass's read allowance is spent) or fails (a read, a capture field it cannot
    parse) marks nothing, so the stretch keeps main's plan; a failure also ends the lookup for the rest of the pass,
    every later load attempt included (``budget.failed``). It only reads capture metadata: it never decodes a
    sibling or adds it to the pass, and it never fails the pass.

    ``by_window`` picks the seeds: main's (False, before the closure, on the pass's allowance, as on main) or the
    ones only the sync window still holds (True: after the page's closure checks, on ``SiblingReads.widened``, where
    a lookup that fails or cannot finish is also counted as a fallback).
    """
    if budget.failed:
        return
    try:
        clusters = [c for c in _held_sync_clusters(recordings, now, silence_gap, lock_delay) if c[0] is by_window]
        if budget.deadline is None and (clusters or not by_window):
            budget.deadline = time.monotonic() + budget.seconds
        for _, device, c_start, c_end, members in clusters:
            left, right = shifted(c_start, -margin), shifted(c_end, margin)
            if left is None or right is None:
                continue  # a window it cannot place: no lookup, main's plan
            found = None
            if budget.left > 0:
                found = _pending_sibling(
                    coll,
                    recordings,
                    unreadable,
                    quarantined=quarantined,
                    budget=budget,
                    device=device,
                    spans=[capture_span_without_transcript(row, lock_delay) for row in members],
                    left=left,
                    right=right,
                    silence_gap=silence_gap,
                    lock_delay=lock_delay,
                    skip_terminal=skip_terminal,
                )
            if found is True:
                for row in members:
                    row[UNLOADED_PENDING_SIBLING] = SIBLING_BY_WINDOW if by_window else True
            elif by_window and found is not False:
                raise TimeoutError('the sync-window sibling allowance is spent')  # counted, then main's plan
    except Exception as error:  # an optional lookup: the pass goes on with main's plan
        budget.failed, budget.left = True, 0
        outcome = 'window_unread' if by_window else 'unread'
        logger.warning('event=v3_settle_siblings outcome=%s exception_type=%s', outcome, type(error).__name__)
        record_fallback(component='other', from_mode='load', to_mode='none', reason='other', outcome='degraded')


def _held_sync_clusters(recordings, now, silence_gap, lock_delay):
    """The held device-sync seeds on the page, clustered by capture time: ``(by_window, device, start, end, rows)``."""
    seeds = []
    for row in recordings.values():
        device = row.get('client_device_id')
        if row.get('claims') or not device_sync_landing(row) or not isinstance(device, str) or not device:
            continue
        start, end = capture_span_without_transcript(row, lock_delay)
        if start is None or end is None:
            continue
        due, late = settle_older_due([row], end, lock_delay)  # the plan's rule: a late landing waits the sync window
        stored = instant(row.get(policy.SETTLE_UNTIL_FIELD)) is not None
        if stored or (late and due is not None and now < due):
            # ``by_window``: no stored wait and past main's lock delay after its landing, so a seed by the window alone.
            by_window = bool(not stored and due and now >= due - policy.settle_older_wait(lock_delay) + lock_delay)
            seeds.append((by_window, device, start, end, row))
    clusters = []
    for by_window, device, start, end, row in sorted(seeds, key=lambda seed: (*seed[:3], seed[4]['id'])):
        # Joined as grouping joins speech: a gap strictly below the silence gap. Main's seeds first, among themselves.
        if clusters and clusters[-1][:2] == (by_window, device) and start - clusters[-1][3] < silence_gap:
            clusters[-1] = (by_window, device, clusters[-1][2], max(clusters[-1][3], end), [*clusters[-1][4], row])
        else:
            clusters.append((by_window, device, start, end, [row]))
    return clusters


def _pending_sibling(
    coll,
    recordings,
    unreadable,
    *,
    quarantined,
    budget,
    device,
    spans,
    left,
    right,
    silence_gap,
    lock_delay,
    skip_terminal,
):
    """True when a pending capture of that same known ``device`` is off the page less than the silence gap from
    ``spans``, as grouping would join it; False when the window holds none; None when the allowance (reads or time)
    ran out first (unknown: the caller keeps main's plan).

    Each RunQuery's whole limit is taken from the allowance before it is sent, and it is never resumed
    (``FIRESTORE_NO_RETRY``: the SDK's resume after a mid-stream error would ask for that limit again), so no call can
    return more than was charged; a finished call gives back what it did not return (an empty one costs one read).
    """
    window = (
        coll.where(filter=FieldFilter('v3_pending', '==', True))
        .where(filter=FieldFilter('started_at', '>=', left))
        .where(filter=FieldFilter('started_at', '<=', right))
        .order_by('started_at')
    )
    cursor = None
    while budget.left > 0:
        remaining = (budget.deadline or 0) - time.monotonic()
        if remaining <= 0:
            return None
        limit = min(SIBLING_PAGE, budget.left)
        budget.left -= limit
        count = 0
        query = (window if cursor is None else window.start_after(cursor)).limit(limit)
        stream = query.stream(retry=FIRESTORE_NO_RETRY, timeout=min(SIBLING_QUERY_SECONDS, remaining))
        for doc in islice(stream, limit):
            count += 1
            cursor = doc
            raw = doc.to_dict() or {}
            if (
                doc.id in recordings
                or doc.id in unreadable
                or doc.id in quarantined
                or raw.get('client_device_id') != device
                or (skip_terminal and terminal_recording(raw))
                or not policy.builder_eligible({**raw, '_v3_unreadable': False})
            ):
                continue
            start, end = capture_span_without_transcript(raw, lock_delay)
            if start is not None and any(
                s_start is not None and max(start - s_end, s_start - end) < silence_gap for s_start, s_end in spans
            ):
                return True
        budget.left += limit - max(1, count)
        if count < limit:
            return False
    return None


@transcript_multipart.bounded_read_attempt
def load(
    uid,
    *,
    conversation_id=None,
    pending_limit=32,
    unlocked_page: UnlockedPage | None = None,
    unlocked_limit=None,
    lease_token=None,
    lease_state: dict[str, Any] | None = None,
    pending_page: PendingPage | None = None,
    interval_page: UnlockedPage | None = None,
    batch_gets=False,
    firestore_client=None,
    sibling_reads: SiblingReads | None = None,
    settle_now: datetime | None = None,
):
    """Load the pass's recording rows, the conversations they feed and the stored outlines.

    ``lease_state``, ``pending_page`` and ``batch_gets`` are experiment lean_builder_pass: the builder lease
    document and the pending page this pass already read are used instead of reading them again, and the
    source rows of a closure round are fetched in one batched read instead of one read each. All three
    change how the same documents are fetched, never which."""
    client = firestore_client or get_firestore_client()
    defer_multipart = not conversation_id and multipart_transcript_write_enabled(uid)
    if account_deletion_blocks_user_work(uid):
        raise Conflict('account_deletion')
    # A listed owner's builder load is an allowance attempt: charged to the caller's own held lease (lease_token)
    # before it reads, or it gets today's bound.
    allowed = _locked_allowance(uid, key='builder')
    if allowed != (0, 0) and not _charge_locked_attempt(client, uid, lease_token):
        allowed = (0, 0)
    coll = user_conversations(client, uid)
    silence_seconds, lock_seconds = boundary_seconds(cohesion=stretch_cohesion_enabled())
    silence_gap, lock_delay = timedelta(seconds=silence_seconds), timedelta(seconds=lock_seconds)
    margin = max(timedelta(minutes=20), silence_gap)
    opened = decode_row(uid, coll.document(conversation_id).get()) if conversation_id else None
    skip_terminal = not conversation_id and bounded_pending_enabled()
    # A listed owner's charge above has just written the lease; only an unlisted owner reuses the claim's copy.
    if lease_state is not None and not conversation_id and allowed == (0, 0):
        state = lease_state
    else:
        state = leases.lease_ref(client, uid, 'builder').get().to_dict() or {}
    state = _without_full_card(uid, state)
    # Only size-held sources freeze to claimed lines when the closure pulls them back in.
    held = _held_ids(state, datetime.now(timezone.utc)) if size_quarantine_filters() else frozenset()
    size_held = held.difference(state.get(SET_ASIDE_REASON_FIELD) or ())
    quarantined = held if unlocked_page is not None and not conversation_id else frozenset()
    quarantined |= recording_intervals.deferred_sources(state, unlocked_page or interval_page)
    scanned_sources = {}
    if pending_page and not conversation_id and _reuse_reconcile_snapshots(uid):
        scanned_sources = {doc.id: doc for doc in pending_page.snapshots if doc.id not in quarantined}
    if conversation_id:
        ids = (opened or {}).get('v3_recording_ids') or []
        if allowed != (0, 0):
            # An allowance load reads at most SOURCE_LIMIT on-open seeds, each once (panel F1 on #26490): the planner
            # appends a window's recording ids uncapped, and the closure's source bound would otherwise apply only
            # after every seed was read. Park as that bound would, before reading any. Unlisted owners keep main's read.
            ids = list(dict.fromkeys(ids))
            if len(ids) > SOURCE_LIMIT:
                metrics.safe_metric(lambda: logger.info('event=v3_locked_closure_seeds outcome=capped'))
                raise Conflict('v3_source_closure_budget')
        pending = [coll.document(rid).get() for rid in ids]
    else:
        # A zero limit seeds only unlocked windows. Otherwise read past the set-aside ids.
        seeded = pending_page.first(pending_limit + len(quarantined)) if pending_page and pending_limit else None
        if seeded is not None:
            pending = list(seeded)
        else:
            pending = list(_oldest_pending(coll, pending_limit + len(quarantined)).stream()) if pending_limit else []
        pending = [doc for doc in pending if doc.id not in quarantined][:pending_limit]
    recordings, unreadable, hold_siblings = {}, {}, None
    for doc in pending:
        row = recording_input(uid, doc, skip_terminal=skip_terminal)
        if row and row.get('_v3_unreadable'):
            unreadable[doc.id] = row
        elif row:
            recordings[doc.id] = row
    if (
        recordings
        and not conversation_id
        and pending_limit
        and len(pending) >= pending_limit
        # Only for an owner the builder settles older stretches for (service.reconcile's switches).
        and settle_older_enabled(uid)
    ):
        sibling_reads = sibling_reads or SiblingReads()
        hold_siblings = functools.partial(
            _hold_for_pending_siblings,
            coll,
            dict(recordings),  # the page: the closure's sources are no seeds
            unreadable,
            quarantined=quarantined,
            now=settle_now or datetime.now(timezone.utc),  # the pass's pre-read settlement clock, when it gives one
            silence_gap=silence_gap,
            lock_delay=lock_delay,
            margin=margin,
            skip_terminal=skip_terminal,
        )
        hold_siblings(budget=sibling_reads)  # main's seeds, on main's allowance
    if recordings and not conversation_id:
        # Pending obligation order is not capture order (late sync can be older).
        latest = max(recordings.values(), key=lambda r: r['started_at'])
        following = next(
            (
                doc
                for doc in coll.where(filter=FieldFilter('v3_pending', '==', True))
                .where(filter=FieldFilter('started_at', '>=', latest['started_at']))
                .order_by('started_at')
                # Widened by the set-aside ids, so they cannot fill the window and hide a healthy successor.
                .limit(33 + len(quarantined)).stream()
                if doc.id not in recordings
                and doc.id not in quarantined
                and not (skip_terminal and terminal_recording(doc.to_dict() or {}))
            ),
            None,
        )
        if following and latest.get('finished_at'):
            next_start = (following.to_dict() or {}).get('started_at')
            if next_start and next_start - latest['finished_at'] < silence_gap:
                latest['_v3_page_continues'] = True
    cache = json.loads(decrypt(state['outline_cache'], uid)) if state.get('outline_cache') else []
    if unlocked_page is not None:
        unlocked_page.remaining, unlocked_page.cursor = frozenset(), None
        unlocked_page.independent, unlocked_page.neighbours = frozenset(), {}
        unlocked_page.fenced, unlocked_page.closed_window = frozenset(), None
        seeded = tuple(doc.id for doc in pending if doc.id in recordings or doc.id in unreadable)
        unlocked_page.seeds, unlocked_page.pending_ids = (len(seeded), 0), seeded
        unlocked_page.quarantined = quarantined
    ordered_unlocked = []
    if not recordings and not state.get('open_id') and not state.get('unlocked_ids') and not opened:
        return unreadable, {}, cache
    existing = {}
    if opened:
        existing[opened['id']] = opened
    elif state.get('open_id') and not conversation_id:
        # Only a commit moves the pointer, so a parked owner's can outlive its window. A window closed since is no
        # root of a parked owner's pass: its closure would count against every seed, and no head is ever named
        # beside a root. A recording it still owes brings it in through its own claims and time. An owner who is not
        # parked loads it once more, which settles its Home fields.
        snapshot = coll.document(state['open_id']).get()
        window = snapshot.to_dict() or {}
        closed = locked_claimant(window) and window['status'] != 'processing'  # its admission can be rolled back
        if closed and state.get('v3_blocked_count'):
            if unlocked_page is not None:
                unlocked_page.closed_window = snapshot.id
        else:
            try:
                opened = _decode_builder_candidate(uid, snapshot, defer_multipart=defer_multipart)
            except (
                MultipartTranscriptUnreadable,
                TranscriptBlobAbsent,
                TranscriptSegmentsDecodeError,
                TranscriptShredded,
            ) as error:
                if not closed:
                    raise
                raise Conflict('recording_decode_unavailable') from error  # parks once; then it is left out
        if opened:
            existing[opened['id']] = opened
            if unlocked_page is not None:
                unlocked_page.independent = _direct_documents(opened)
    queried = set()
    by_claims = closure_by_claims()
    # load() is the builder pass's loader (it reads the builder lease); derive uses load_derive.
    extra_rows, extra_bytes = allowed
    # Never admit more rows than the batch cap can commit, even with no sources (F4): a bigger closure would load,
    # plan and then park on LockedBatchCap. The origin bound itself is never lowered.
    row_limit = DERIVED_LIMIT + min(extra_rows, max(0, _committable_rows(0) - DERIVED_LIMIT))
    # One budget of fetched derived documents for the whole allowance load, repeats included: a row that spans
    # several interval queries, or that a claim read and a time query both return, is counted each time. Claim and
    # unlocked reads are refused before reading; an interval query asks for one document past what is left, so the
    # load reads at most fetch_budget + 1 derived documents (that sentinel detects the overflow and ends the load).
    fetch_budget = LOCKED_FETCH_FACTOR * row_limit if allowed != (0, 0) else None
    fetched = 0

    def fetch(count):
        nonlocal fetched
        fetched += count
        if fetch_budget is not None and fetched > fetch_budget:
            raise Conflict('v3_derived_budget')

    def committable():
        # Past the origin bound, the closure must still fit the batch cap with the sources loaded so far.
        if extra_rows and len(existing) > max(DERIVED_LIMIT, _committable_rows(len(recordings) + len(unreadable))):
            raise Conflict('v3_derived_budget')

    sizes = {cid: _projection_transcript_bytes(row) for cid, row in existing.items()}
    locked = {cid for cid, row in existing.items() if locked_claimant(row)}
    loaded_bytes = sum(sizes.values())
    locked_bytes = sum(sizes[cid] for cid in locked)

    def add(row):
        # Checked per document, so an overflowing closure stops reading and decoding at the bound.
        nonlocal loaded_bytes, locked_bytes
        cid = row['id']
        if cid in sizes:
            loaded_bytes -= sizes[cid]
            if cid in locked:
                locked_bytes -= sizes[cid]
                locked.discard(cid)
        sizes[cid] = _projection_transcript_bytes(row)
        loaded_bytes += sizes[cid]
        if locked_claimant(row):
            locked.add(cid)
            locked_bytes += sizes[cid]
        existing[cid] = row
        # Rewritable rows keep the original bound. Locked claimants may also use the allowance.
        if (
            len(existing) - len(locked) > DERIVED_LIMIT
            or loaded_bytes - locked_bytes > DERIVED_BYTES
            or len(existing) > row_limit
            or loaded_bytes > DERIVED_BYTES + extra_bytes
        ):
            raise Conflict('v3_derived_budget')
        committable()

    if not conversation_id:
        limit = min(8, pending_limit) if unlocked_limit is None else unlocked_limit
        ordered_unlocked = _select_unlocked(state, existing, limit, unlocked_page)
        if unlocked_page is not None:
            unlocked_page.seeds = (unlocked_page.seeds[0], len(ordered_unlocked))
        for start in range(0, len(ordered_unlocked), CLAIM_READ_CHUNK):
            ids = ordered_unlocked[start : start + CLAIM_READ_CHUNK]
            fetch(len(ids))
            for snapshot in client.get_all([coll.document(cid) for cid in ids]):
                raw = snapshot.to_dict() or {} if snapshot.exists else {}
                if not raw.get('v3_unlocked') or raw.get('deleted'):
                    continue
                try:
                    row = _decode_builder_candidate(uid, snapshot, raw=raw, defer_multipart=defer_multipart)
                except (TranscriptBlobAbsent, TranscriptShredded) as error:
                    # Keep the published owner in place when its transcript is unavailable.
                    raise Conflict('recording_decode_unavailable') from error
                if row:
                    add(row)
                    if unlocked_page is not None:
                        # Loaded on its own, not through a pending seed: never charged to the seed.
                        unlocked_page.independent = unlocked_page.independent | _direct_documents(row)

    missing = set()
    # Set-aside heads a loaded recording's time meets (_heads_met), and the recordings already checked for it.
    fence, fenced = set(), set()
    # Follow linked recordings until the closure converges. Each round adds at least one recording and
    # derived rows stay bounded by the pass row_limit; a fixed hop depth failed the same owner on every retry.
    for _round in range(LIMIT + 1):
        ids = {rid for row in existing.values() for rid in row.get('v3_recording_ids') or []}
        ids.update(
            p['recording_id']
            for row in existing.values()
            for p in row.get('recording_pieces') or []
            if p['recording_id'] != row['id']
        )
        ids.update(fence)
        unseen = ids - recordings.keys() - unreadable.keys() - missing
        # Every source read counts, missing ones included, and the bound is checked before reading.
        if len(recordings) + len(unreadable) + len(missing) + len(unseen) > SOURCE_LIMIT:
            raise Conflict('v3_source_closure_budget')
        reused = {}
        for rid in unseen & scanned_sources.keys():
            row = recording_input(uid, scanned_sources[rid], skip_terminal=skip_terminal)
            if row and not row.get('_v3_unreadable'):
                reused[rid] = row
        # Merge the scan hits back in the same order as an all-fresh closure.
        fresh_sources = _source_snapshots(client, coll, sorted(unseen - reused.keys()), batched=batch_gets)
        for rid in sorted(unseen):
            row = reused.get(rid)
            if row is None:
                _, source = next(fresh_sources)
                row = recording_input(uid, source, skip_terminal=skip_terminal)
            if not row:
                missing.add(rid)
            elif row.get('_v3_unreadable'):
                unreadable[rid] = row
            else:
                recordings[rid] = row
        if unlocked_page is not None and quarantined - fence:
            # Seeds and every source the closure read, owed or not: none is planned without a set-aside head
            # of its time. The head loads next round like any source, and its own closure follows.
            new = [recordings[rid] for rid in recordings.keys() - fenced]
            fenced.update(recordings)
            met = _heads_met(client, uid, coll, state, quarantined - fence, new, unlocked_page)
            if met:
                fence |= met
                unlocked_page.fenced = frozenset(fence)
        fresh = [r for rid, r in recordings.items() if rid not in queried and r and r.get('started_at')]
        if not fresh:
            break
        # Every row a loaded recording's claims name owns some of its lines: load those exactly, by id.
        claimed: set[str] = set()
        for r in fresh if by_claims else ():
            for c in r.get('claims') or []:
                cid = c.get('conversation_id') if isinstance(c, dict) else None
                if isinstance(cid, str) and cid not in existing:
                    claimed.add(cid)
        # Refuse before reading when the ids alone overflow, and read in chunks so a byte overflow stops early.
        if len(existing) + len(claimed) > row_limit:
            raise Conflict('v3_derived_budget')
        ordered = sorted(claimed)
        for start in range(0, len(ordered), CLAIM_READ_CHUNK):
            chunk = ordered[start : start + CLAIM_READ_CHUNK]
            fetch(len(chunk))
            for snapshot in client.get_all([coll.document(cid) for cid in chunk]):
                raw = snapshot.to_dict() or {} if snapshot.exists else {}
                if raw.get('v3_derived'):
                    row = _decode_builder_candidate(uid, snapshot, raw=raw, defer_multipart=defer_multipart)
                    if row:
                        add(row)
        # Only a recording that can still be replanned needs its neighbours by time: a pending one (new
        # speech), one an open window holds, or one with speech and no claims. A settled recording's lines
        # all belong to the rows its claims name; a time query around it chained through the owner's whole
        # contiguous history and parked heavy owners on v3_derived_budget.
        open_sources = {
            rid
            for row in existing.values()
            if row.get('status') == 'in_progress' or row.get('v3_unlocked')
            for rid in row.get('v3_recording_ids') or []
        }
        # Query disjoint affected source windows separately: historical sync must
        # not scan every conversation between its recorded day and today's live row.
        intervals = []
        for row in sorted(fresh, key=lambda r: r['started_at']):
            settled = row.get('claims') or not row.get('transcript_segments')
            if by_claims and settled and not row.get('v3_pending') and row['id'] not in open_sources:
                continue
            left = row['started_at'] - margin
            right = min(speech_end(row), datetime.now(timezone.utc) + timedelta(minutes=5)) + margin
            if intervals and left <= intervals[-1][1]:
                intervals[-1][2].append((row['id'], left, right))
                intervals[-1] = (intervals[-1][0], max(intervals[-1][1], right), intervals[-1][2])
            else:
                intervals.append((left, right, [(row['id'], left, right)]))
        for left, right, asked in intervals:
            snapshots = (
                coll.where(filter=FieldFilter('v3_derived', '==', True))
                .where(filter=FieldFilter('finished_at', '>=', left))
                .where(filter=FieldFilter('started_at', '<=', right))
                .limit(min(row_limit, fetch_budget - fetched if fetch_budget is not None else row_limit) + 1)
                .stream()
            )
            for count, doc in enumerate(snapshots, 1):
                if count > row_limit:
                    raise Conflict('v3_derived_budget')
                fetch(1)
                row = _decode_builder_candidate(uid, doc, defer_multipart=defer_multipart)
                if row:
                    add(row)
                    if unlocked_page is not None:
                        _record_neighbour(unlocked_page.neighbours, asked, row)
        queried.update(row['id'] for row in fresh)
    else:
        raise Conflict('v3_source_closure_budget')
    committable()
    preview_sources = {
        rid
        for row in existing.values()
        if row.get('v3_unlocked') and not row.get('deleted')
        for rid in row.get('v3_recording_ids') or ()
    }
    for rid in preview_sources & unreadable.keys():
        # Fail closed when an otherwise eligible source temporarily cannot be
        # decoded. Replanning without it could clear the preview's index and wake.
        if skip_terminal and terminal_recording(unreadable[rid]):
            continue
        if policy.builder_eligible({**unreadable[rid], '_v3_unreadable': False}):
            raise Conflict('recording_decode_unavailable')
    _mark_successor_pending(coll, recordings, uid=uid, firestore_client=client)
    attach_finish_predecessors(coll, recordings, existing)
    attach_home_owners(client, coll, existing)
    if hold_siblings and sibling_reads and not sibling_reads.failed:
        # Only a page that passed its closure checks looks up the seeds the sync window alone holds, in a scope of its
        # own: main's lookups keep their reads, their failure flag and their seconds for every later load attempt.
        started = time.monotonic()
        hold_siblings(budget=sibling_reads.widened(), by_window=True)
        if sibling_reads.deadline is not None:
            sibling_reads.deadline += time.monotonic() - started
    if unlocked_page is not None:
        unlocked_page.remaining = frozenset(
            set(state.get('unlocked_ids') or ()) - existing.keys() - set(ordered_unlocked)
        )
        cursor = ordered_unlocked[-1] if ordered_unlocked else state.get('v3_unlocked_cursor')
        unlocked_page.cursor = cursor if unlocked_page.remaining else None
    # Last, so every read above (time neighbours, successors, sibling holds) is main's.
    for rid in recordings.keys() & (held - size_held):
        recordings[rid][HELD_WHOLE] = True
    frozen = sorted(recordings.keys() & size_held)
    if frozen:
        owed = sum(freeze_size_held(recordings[rid]) for rid in frozen)
        metrics.safe_metric(
            lambda: logger.info('event=v3_size_held_frozen recordings=%d owed_lines=%d', len(frozen), owed)
        )
    return {**recordings, **unreadable}, existing, cache


def _source_snapshots(client, coll, ids, *, batched):
    """Each id with its document, in the given order: one read each, or one batched read per chunk."""
    if not batched:
        for rid in ids:
            yield rid, coll.document(rid).get()
        return
    for start in range(0, len(ids), CLAIM_READ_CHUNK):
        chunk = ids[start : start + CLAIM_READ_CHUNK]
        # BatchGet can return snapshots out of order, including missing documents.
        snapshots = {snapshot.reference.id: snapshot for snapshot in client.get_all([coll.document(i) for i in chunk])}
        for rid in chunk:
            yield rid, snapshots[rid]


def _mark_successor_pending(coll, recordings, *, uid=None, firestore_client=None):
    """Keep the open stretch open while a recording after one of its sources is captured or transcribed.

    Batch recordings get no transcript until they seal. Two seals cut speech that can go on in the next recording:
    listen rotation (the latest recording carries the cap stamp; main's lookup and hold, unchanged) and, under capture
    continuity, a seal that cut live speech, such as a socket reconnect (``_live_cut``). Each such live seal gets its
    own lookup anchored at its last line, most recent first: only batch captures from its device that open within
    policy.LIVE_SEAL_GAP of that line count, read in pages so other rows cannot hide them, and all the lookups of a
    pass read at most SUCCESSOR_READS documents; a successor the user ended fences off later captures
    (``_hold_on_first``). A held source carries outline.SUCCESSOR_HOLD: the last stretch holding it stays open
    whichever device spoke last. Waits: policy.successor_hold_until.
    """
    # Only decoded speech counts: a terminal row loaded undecoded may still hold an offloaded transcript pointer.
    spoken = [
        r
        for r in recordings.values()
        if isinstance(r.get('transcript_segments'), list)
        and r['transcript_segments']
        and r.get('started_at')
        and not terminal_recording(r)
    ]
    if not spoken:
        return
    latest = max(spoken, key=speech_end)
    if latest.get('_v3_page_continues'):
        return
    now = datetime.now(timezone.utc)
    cap = _rotation_cap(latest)
    if cap is not None:
        silence_gap = timedelta(seconds=boundary_seconds(cohesion=stretch_cohesion_enabled())[0])
        end = speech_end(latest)
        query = (
            coll.where(filter=FieldFilter('started_at', '>', latest['started_at']))
            .order_by('started_at')
            .select(SUCCESSOR_FIELDS)
        )
        for doc in query.limit(8).stream():
            raw = doc.to_dict() or {}
            start = raw.get('started_at')
            if not start or start - end >= silence_gap:
                break
            if (
                doc.id != latest['id']
                and raw.get('recording') is True
                and not raw.get('deleted')
                and not raw.get(policy.OWNER_DELETED)
                and not (bounded_pending_enabled() and raw.get('discarded'))
                and not raw.get('sync_merged_into')
                and raw.get('data_protection_level') != 'private'
                and policy.awaiting_transcript(raw, now, cap)
            ):
                latest['_v3_page_continues'] = True
                return
    if not capture_continuity_enabled():
        return
    memo = {}

    def landed(cid, raw):
        if cid not in memo:
            memo[cid] = _capture_landed(uid, cid, raw, firestore_client)
        return memo[cid]

    cuts = [(cut, row) for row in spoken if (cut := _live_cut(row, now)) is not None]
    reads = 0
    for cut, source in sorted(cuts, key=lambda item: item[0], reverse=True):
        if source.get(SUCCESSOR_HOLD):
            continue
        window = (
            coll.where(filter=FieldFilter('started_at', '>', cut - policy.CAPTURE_SKEW))
            .where(filter=FieldFilter('started_at', '<', cut + policy.LIVE_SEAL_GAP))
            .order_by('started_at')
            .select(SUCCESSOR_FIELDS)
        )
        cursor = None
        while reads < SUCCESSOR_READS:
            limit = min(SUCCESSOR_PAGE, SUCCESSOR_READS - reads)
            page = list((window if cursor is None else window.start_after(cursor)).limit(limit).stream())
            reads += max(1, len(page))  # an empty query still costs a read
            if _hold_on_first(source, page, source['client_device_id'], now, landed):
                break
            if len(page) < limit:
                break
            cursor = page[-1]


def _hold_on_first(source, docs, device, now, landed):
    """Hold ``source`` on its first successor in ``docs`` that still awaits; True once decided.

    Successors are ``device``'s live batch captures. One the user ended (a stored Finish) decides too, held or not,
    even once discarded: no later capture continues the speech it ended. Any other discarded one never holds."""
    for doc in docs:
        raw = doc.to_dict() or {}
        if (
            doc.id == source['id']
            or raw.get('recording') is not True
            or not raw.get('started_at')
            or raw.get('deleted')
            or raw.get(policy.OWNER_DELETED)
            or raw.get('sync_merged_into')
            or raw.get('data_protection_level') == 'private'
            or raw.get('client_device_id') != device
            or raw.get('record_lane_owner') != LIVE_BATCH_OWNER
        ):
            continue
        if raw.get('discarded'):
            if policy.explicitly_ended(raw):
                return True
            continue
        until = policy.successor_hold_until(raw, now, policy.TRANSCRIPT_WAIT, functools.partial(landed, doc.id, raw))
        if until is not None:
            source[SUCCESSOR_HOLD] = until
            return True
        if policy.explicitly_ended(raw):
            return True
    return False


def _rotation_cap(row):
    """The cap of a recording listen rotation sealed (a valid ROTATION_CAP_FIELD); else None."""
    cap = row.get(policy.ROTATION_CAP_FIELD)
    return cap if type(cap) in (int, float) and 0 < cap <= 3600 else None


def _live_cut(row, now):
    """Where the last line of a recording ends, when its server seal cut that speech live; else None.

    Listen seals for quiet no sooner than CONTINUE_GAP_SECONDS after the last speech, so a seal (the server close
    stamp, never finished_at: that is the last archived audio frame) within policy.LIVE_SEAL_GAP of the last
    line, either side within policy.CAPTURE_SKEW, came while the speech went on. An ended capture was meant to
    end; a seal older than both waits can hold nothing any more. A rotation seal is never one: main's rotation
    hold alone decides it.
    """
    closed = policy.capture_closed_at(row)
    device = row.get('client_device_id')
    if (
        closed is None
        or _rotation_cap(row) is not None
        or row.get('status') == 'in_progress'
        or row.get('v3_manual_end')
        or row.get('v3_manual_end_requested')
        or not isinstance(device, str)
        or not device
        or now - closed >= 2 * policy.TRANSCRIPT_WAIT + policy.LIVE_SEAL_GAP
    ):
        return None
    ends = []
    for segment in row.get('transcript_segments') or []:
        try:
            if str(segment.get('text') or '').strip():
                ends.append(row['started_at'] + timedelta(seconds=float(segment.get('end') or 0)))
        except (TypeError, ValueError):
            continue
    last = max(ends, default=None)
    return last if last is not None and -policy.CAPTURE_SKEW <= closed - last < policy.LIVE_SEAL_GAP else None


def _capture_landed(uid, cid, row, firestore_client):
    """A closed batch capture can carry no more speech: proven silent, or every unit of its latest seal projected.

    Projection stamps the second durably, with the sibling completion (capture_end.units_landed). A seal completed
    before that stamp existed can still show it through the capture ledger's best-effort transcribed transition
    (capture_end.seal_proof: one read with a short timeout, once per successor per load). A first projected unit
    proves nothing, nor does a unit held for recovery: it may still owe speech.
    """
    if empty_transcription.terminal(row) or capture_end.units_landed(row):
        return True
    if (
        row.get(capture_end.UNITS_LANDED_FIELD)  # the stamp of an older seal: this one's units are still owed
        or row.get('record_lane_owner') != LIVE_BATCH_OWNER
        or not row.get('record_projection_revision')
        or uid is None
        or not pipeline_ledger_enabled()
    ):
        return False
    try:
        ledger = capture_end_store.load_ledger(uid, cid, firestore_client=firestore_client, timeout=LEDGER_TIMEOUT)
    except Exception as error:
        metrics.safe_metric(
            lambda: logger.warning('event=v3_successor_hold outcome=ledger_read_error type=%s', type(error).__name__)
        )
        return False
    return ledger is not None and capture_end.seal_proof({**row, 'id': cid}, ledger) == 'proven'


# The reconnect lookups of one pass: pages of SUCCESSOR_PAGE, at most SUCCESSOR_READS documents in all. Each window
# spans about two minutes around a cut, so in practice one page of one or two documents.
SUCCESSOR_PAGE = 16
SUCCESSOR_READS = 64
# The optional ledger read is on the builder's path: never let it stall the pass.
LEDGER_TIMEOUT = 3.0
# The lane a live socket's capture records in; a reconnect's successor is one (utils/conversations/lifecycle.py).
LIVE_BATCH_OWNER = 'batch_live_v1'
SUCCESSOR_FIELDS = [
    'started_at',
    'created_at',
    'finished_at',
    'status',
    'recording',
    'deleted',
    policy.OWNER_DELETED,
    'discarded',
    'sync_merged_into',
    'data_protection_level',
    'client_device_id',
    'record_lane_owner',
    'record_projection_revision',
    'record_upload_failed',
    'finalization_status',
    'record_sealed_at',
    'record_admitted_at',
    'home_transcription_pending_at',
    'v3_manual_end',
    'v3_manual_end_requested',
    policy.FINISH_STAMP_FIELD,
    capture_end.UNITS_LANDED_FIELD,
    # empty_transcription.terminal and capture_end.seal_proof
    'record_transcription_empty',
    'episode_transcription_pending_at',
    'record_upload_sessions',
    'record_audio_partial',
    'record_audio_closed',
    'server_batch_audio_closed',
    'server_batch_audio_start',
    'server_batch_audio_end',
    'summary_output_present',
    'summary_completed_at',
    capture_end.HOLD_FIELD,
]


def unique_claims(claims):
    """Identical claims (same conversation, same span) are one claim; order of first appearance is kept."""
    return list({(c.get('conversation_id'), c.get('start'), c.get('end')): c for c in claims}.values())


# Derived-row bytes per transaction, and every write in it (rows, source claim updates, lease): batches
# split on whichever fills first, so the source rewrites each batch repeats count against the request.
BATCH_ROW_BYTES = 2 * 1024 * 1024
BATCH_WRITE_BYTES = 8 * 1024 * 1024
# Primary writes include rows, claims and the lease. The outbox shares Firestore's 500-write commit limit.
BATCH_MAX_WRITES = 450


def _deleted_feeders(gone, rows, existing):
    """The recordings whose speech plans the ids in ``gone`` (planned ids that hold a deletion tombstone).

    Empty unless every one of them is a new window (no stored row, no patched neighbour): only then is the
    deleted id the plan's own, made from these recordings and nothing else.
    """
    planned = [row for row in rows if row['id'] in gone]
    if len(planned) != len(gone) or any(row['id'] in existing for row in planned):
        return ()
    return tuple(sorted({rid for row in planned for rid in _direct_documents(row) - {row['id']}}))


def _deleted_head(gone, rows, existing, recordings):
    """The one pending recording a ``target_deleted`` park is pinned on (Conflict.head), or None: the recording
    that alone feeds every new window planned under a deleted id. The recordings behind it are held up by
    nothing else."""
    feeders = _deleted_feeders(gone, rows, existing)
    if len(feeders) != 1:
        return None
    return feeders[0] if (recordings.get(feeders[0]) or {}).get('v3_pending') is True else None


def _deleted_targets(gone, rows, existing, recordings):
    """What a ``target_deleted`` park may log about the planned ids that hold a deletion tombstone: how many are
    new windows, stored rows or patched neighbours, and how many recordings (and pending ones) feed them."""
    planned = [row for row in rows if row['id'] in gone]
    sources = {rid for row in planned for rid in row.get('v3_recording_ids') or ()}
    stored = sum(row['id'] in existing for row in planned)
    return 'targets=%d new=%d stored=%d patched=%d sources=%d pending_sources=%d' % (
        len(gone),
        len(planned) - stored,
        stored,
        len(gone) - len(planned),
        len(sources),
        sum(bool((recordings.get(rid) or {}).get('v3_pending')) for rid in sources),
    )


# The load's time query reaches this far around a recording it replans (load: margin).
NEIGHBOUR_REACH = timedelta(minutes=20)


def _existing_targets(taken, rows, recordings):
    """What a ``target_exists`` park may log about the stored documents that hold a new window's id, to tell why
    the load did not bring them in: not a builder row (``derived``), named by a loaded recording's claims or
    within the time query of a loaded pending recording (the load saw it and dropped it), fed by a loaded
    recording that does not claim it, or none of these. Kinds and counts only."""
    planned = {row['id']: row for row in rows}
    pending = [r for r in recordings.values() if r.get('v3_pending') and isinstance(r.get('started_at'), datetime)]
    claimed = {
        c.get('conversation_id') for r in recordings.values() for c in r.get('claims') or () if isinstance(c, dict)
    }

    def near(doc):
        start, end = doc.get('started_at'), doc.get('finished_at') or doc.get('started_at')
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            return False
        return any(
            end >= r['started_at'] - NEIGHBOUR_REACH and start <= speech_end(r) + NEIGHBOUR_REACH for r in pending
        )

    docs = list(taken.items())
    return (
        'targets=%d derived=%d open=%d deleted=%d discarded=%d same_start=%d fed_by_loaded=%d claimed_by_loaded=%d '
        'near_pending=%d'
        % (
            len(docs),
            sum(bool(doc.get('v3_derived')) for _, doc in docs),
            sum(doc.get('status') == 'in_progress' for _, doc in docs),
            sum(bool(doc.get('deleted')) for _, doc in docs),
            sum(bool(doc.get('discarded')) for _, doc in docs),
            sum(doc.get('started_at') == planned[cid].get('started_at') for cid, doc in docs),
            sum(bool(set(doc.get('v3_recording_ids') or ()) & recordings.keys()) for _, doc in docs),
            sum(cid in claimed for cid, _ in docs),
            sum(near(doc) for _, doc in docs),
        )
    )


def fixed_write_bytes(recordings, rows, encrypted_cache):
    """Estimated bytes every batch writes besides its rows: each source's claim update and the lease."""
    # The cached portion of the lease is bounded inside each transaction, after its other fields are known.
    total = min(_encoded_bytes(encrypted_cache), outline_cache_storage.HARD_DOCUMENT_LIMIT)
    for rid, recording in recordings.items():
        spans = sum(
            len(row.get('_v3_claims', {}).get(rid) or [None]) for row in rows if rid in row.get('v3_recording_ids', [])
        )
        claims = unique_claims(recording.get('claims') or [])
        total += _encoded_bytes(claims) + spans * 120 + 200
        if recording.get('_v3_derive'):
            total += _encoded_bytes(backfill_conversion(recording))
    return total


def _parked(tx, ref, row):
    if row.get(policy.OWNER_DELETED):
        return True
    if not _needs_marker_read(row, ref):
        return False
    marker = ref.parent.parent.collection('deleted_conversations').document(ref.id).get(transaction=tx)
    return _blocks_source(marker, row)


def mark_pending(uid, cid, *, manual_end=False, firestore_client=None, owed=None):
    """True when the recording owes a wake. ``owed`` (SCA-6050 C1): a dict filled with ``since``, the stored
    ``v3_pending_since`` if the recording was already pending before this mark (this transaction's read), else None."""
    client = firestore_client or get_firestore_client()
    ref = user_conversations(client, uid).document(cid)
    # Bookkeeping only (conversations_v3_collisions.marked): what this mark changed and whether it met a lock.
    tries, changed, started = [0], ['skipped'], time.monotonic()
    since_seen: list[datetime | None] = [None]

    skip_unchanged = skip_unchanged_writes_enabled()

    @track_queue_transaction(firestore.transactional)
    def mark(tx):
        tries[0] += 1
        row = ref.get(transaction=tx).to_dict() or {}
        note_stored_conversation(tx, ref, row)
        if not row.get('recording') or row.get('deleted') or _parked(tx, ref, row):
            changed[0] = 'skipped'
            return False, None
        since = row.get('v3_pending_since')  # the owed epoch (``owed``); each retried try answers from its own read
        since_seen[0] = since if row.get('v3_pending') is True and isinstance(since, datetime) else None
        # True still owes a wake even when the durable marker is already set.
        # A legacy marker without a timestamp is invisible to the ordered loader and sweeper.
        if (
            skip_unchanged
            and row.get('v3_pending') is True
            and isinstance(row.get('v3_pending_since'), datetime)
            and (not manual_end or row.get('v3_manual_end') is True)
        ):
            # Already marked: no write now, but the read still took the row's lock inside a transaction.
            changed[0] = 'already_pending'
            return True, 'skipped'
        # The landing time (SPEECH_LANDED_FIELD) is stamped by the transaction that commits the speech,
        # not here: a reconcile can run between that commit and this re-arm.
        update = {'v3_pending': True, 'v3_pending_since': row.get('v3_pending_since') or datetime.now(timezone.utc)}
        if manual_end:
            update['v3_manual_end'] = True
        changed[0] = 'already_pending' if all(row.get(k) == v for k, v in update.items()) else 'armed'
        stage_conversation_flow(tx, row, update)
        tx.update(ref, update)
        return True, 'written'

    try:
        should_enqueue, outcome = mark(client.transaction())
    except Exception as error:
        collisions.marked('failed', tries[0], time.monotonic() - started, error)
        raise
    collisions.marked(changed[0], tries[0], time.monotonic() - started)
    if outcome:
        metrics.projection_writes('mark_pending', int(outcome == 'written'), int(outcome == 'skipped'))
    if owed is not None:
        owed['since'] = since_seen[0] if should_enqueue else None
    return should_enqueue


def promote_manual_end(uid, cid, *, firestore_client=None):
    """Turn a stored manual-end request into the cut. True when this call wrote it.

    Called once the whole recording will land as one transcript. It does not mark the recording
    pending when no speech has landed: the transcript write that follows owns that wake, so a
    recording with no speech costs no reconcile.
    """
    client = firestore_client or get_firestore_client()
    ref = user_conversations(client, uid).document(cid)

    @track_queue_transaction(firestore.transactional)
    def promote(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if (
            not row.get('recording')
            or not row.get('v3_manual_end_requested')
            or row.get(policy.NATIVE_MANUAL_STOP)
            # The cut is materialised from finished_at; without it the marker would be inert.
            or not row.get('finished_at')
            or row.get('v3_manual_end')
            or row.get('deleted')
            or row.get('discarded')
            or _parked(tx, ref, row)
        ):
            return False
        update: dict[str, Any] = {'v3_manual_end': True}
        if row.get('v3_speech_landed_at') is not None:
            # Speech already landed, so its reconcile may have run without the cut. Leave the
            # recording pending: the sweep re-enqueues an owner whose pending is older than ten minutes.
            update.update(v3_pending=True, v3_pending_since=row.get('v3_pending_since') or datetime.now(timezone.utc))
        stage_conversation_flow(tx, row, update)
        tx.update(ref, update)
        return True

    return promote(client.transaction())


def _projection_snapshots(client, coll, tx, ids, *, batch_reads):
    if not batch_reads:
        for cid in ids:
            yield cid, coll.document(cid).get(transaction=tx)
        return
    for start in range(0, len(ids), CLAIM_READ_CHUNK):
        chunk = ids[start : start + CLAIM_READ_CHUNK]
        # BatchGet can return snapshots out of order, including missing documents.
        snapshots = {
            snapshot.reference.id: snapshot
            for snapshot in client.get_all([coll.document(cid) for cid in chunk], transaction=tx)
        }
        for cid in chunk:
            yield cid, snapshots[cid]


def _blocks_source(marker, row):
    """A redirect can be on the source itself. A bare marker cannot prove who wrote it."""
    return marker.exists and not row.get('sync_merged_into') and not (marker.to_dict() or {}).get('sync_merged_into')


def _leave_queue(row):
    patch = {}
    if row.get('v3_pending') is True:
        patch['v3_pending'] = False
    if 'v3_pending_since' in row:
        patch['v3_pending_since'] = firestore.DELETE_FIELD
    return patch


def _set_aside_deleted(client, uid, ids):
    """Take recordings their owner deleted out of the builder's work. Their rows stay for the deletion to remove.

    Never raises: the next pass meets a recording that is left here again.
    """
    user = client.collection('users').document(uid)
    recording = user_conversations(client, uid)

    @track_queue_transaction(firestore.transactional)
    def mark(tx, rid):
        deletion = account_deletion_document(uid, firestore_client=client).get(transaction=tx)
        if account_deletion_marker_blocks_access(
            marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
        ):
            return False
        marker = user.collection('deleted_conversations').document(rid).get(transaction=tx)
        snapshot = recording.document(rid).get(transaction=tx)
        row = snapshot.to_dict() or {}
        if not _blocks_source(marker, row) or not snapshot.exists or row.get(policy.OWNER_DELETED):
            return False
        patch = _leave_queue(row)
        if not _needs_marker_read(row, recording.document(rid)):
            patch[policy.OWNER_DELETED] = True
        if not patch:
            return False
        stage_conversation_flow(tx, row, patch)
        tx.update(recording.document(rid), patch)
        return True

    marked = left = 0
    for rid in ids:
        try:
            marked += run_preloaded_transaction_with_contention_retry(client, mark, rid)
        except Exception as error:
            left += 1
            logger.warning('event=v3_owner_deleted outcome=left error=%s', type(error).__name__)
    metrics.safe_metric(lambda: metrics.SET_ASIDE.labels('source_deleted', 'set_aside').inc(marked))
    metrics.safe_metric(lambda: metrics.SET_ASIDE.labels('source_deleted', 'left').inc(left))


def _unlocked_lease_update(lease, batch_rows, planned, page, key, clear_pending, final):
    indexed = set(lease.get('unlocked_ids') or ())
    unlocked = {row['id'] for row in batch_rows if row.get('v3_unlocked') and not row.get('deleted')}
    update = {}
    if key == 'builder' and clear_pending and final:
        # A partial pass retires only visited obligations, including across intermediate batches.
        remaining = indexed & (page.remaining | page.interval_cards) if page is not None else set()
        if page is not None and page.interval_retries != (lease.get(recording_intervals.RETRIES) or {}):
            update[recording_intervals.RETRIES] = page.interval_retries
        if indexed or planned:
            update['unlocked_ids'] = sorted(planned | remaining)
        if page is not None and lease.get('v3_unlocked_cursor') != page.cursor:
            update['v3_unlocked_cursor'] = page.cursor
    elif indexed or unlocked:
        update['unlocked_ids'] = sorted((indexed - {row['id'] for row in batch_rows}) | unlocked)
    return update


def _source_quarantine_patch(
    recording: dict[str, Any],
    observed_recording: dict[str, Any] | None,
    claims: Any,
    rows_by_id: dict[str, dict[str, Any]],
    existing: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Mirror pre-pairing quarantine + 30d TTL onto source recordings whose claims all target quarantined rows."""
    if recording.get('capture_time_trust') == 'untrusted' and claims and not is_opened(observed_recording or recording):
        claim_targets: list[dict[str, Any]] = []
        all_quarantined = True
        for claim in claims:
            cid = claim.get('conversation_id') if isinstance(claim, dict) else None
            target = (rows_by_id.get(cid) or existing.get(cid)) if isinstance(cid, str) and cid else None
            if target is None or not is_pre_pairing_quarantined(target):
                all_quarantined = False
                break
            claim_targets.append(target)
        if all_quarantined and claim_targets:
            held = is_pre_pairing_quarantine_held(observed_recording or recording) or any(
                is_pre_pairing_quarantine_held(target) for target in claim_targets
            )
            patch: dict[str, Any] = {
                QUARANTINE_FIELD: True,
                'home_hidden_reason': QUARANTINE_REASON,
            }
            if held:
                patch[QUARANTINE_HOLD_FIELD] = True
                patch[QUARANTINE_EXPIRES_FIELD] = None
            else:
                prior_expires = utc_datetime((observed_recording or recording).get(QUARANTINE_EXPIRES_FIELD))
                target_expires = [
                    exp
                    for target in claim_targets
                    if (exp := utc_datetime(target.get(QUARANTINE_EXPIRES_FIELD))) is not None
                ]
                if (expires_at := prior_expires or (min(target_expires) if target_expires else None)) is not None:
                    patch[QUARANTINE_EXPIRES_FIELD] = expires_at
            return patch
    if (observed_recording or {}).get(QUARANTINE_FIELD) or (observed_recording or {}).get(QUARANTINE_HOLD_FIELD):
        return {
            QUARANTINE_FIELD: False,
            QUARANTINE_EXPIRES_FIELD: None,
            QUARANTINE_HOLD_FIELD: None,
            'home_hidden_reason': None,
        }
    return {}


def commit_projection(
    uid,
    token,
    recordings,
    existing,
    rows,
    cache,
    *,
    clear_pending=True,
    remove=(),
    removed_ids: set[str] | None = None,
    retire=None,
    settle=None,
    key='builder',
    bounded_pending_limit=None,
    unlocked_page=None,
    firestore_client=None,
):
    """Commit derived rows and source claims; returns the ids of source recordings that kept moving.

    On success, remove confirmed deleted targets from the caller's list so post-commit
    work sees only surviving windows.

    ``retire`` (live re-derive only) maps a row id to the soft-retirement patch the final batch applies:
    its claims leave every loaded recording with the same commit that writes the rows absorbing them.
    ``removed_ids``, if supplied, receives only the backfill removals committed by the final batch.

    A recording that only received more speech during the pass does not fail the commit (a live
    wearer would otherwise starve every pass): the windows planned from the loaded snapshot commit,
    its claims merge onto the re-read document and it stays v3_pending so the next pass reads the
    new speech. Derived rows and any other source change keep the strict source_changed fence.
    """
    client = firestore_client or get_firestore_client()
    retire = dict(retire or {})
    settle = dict(settle or {})
    validate_final_patches(rows, existing, key, retire, remove, settle)
    neighbours = NeighbourUpdates(
        rows, existing, key=key, clear_pending=clear_pending, retire=retire, remove=remove, settle=settle
    )
    locking_sync = locking_sync_sources(key, rows, existing, recordings)
    moved = set()
    coll = user_conversations(client, uid)
    held = leases.lease_ref(client, uid, key)
    open_ids = [r['id'] for r in rows if r['status'] == 'in_progress' and not r.get('deleted')]
    if len(open_ids) > 1:
        raise Conflict('multiple_open_conversations')
    dropped = {*existing, *([unlocked_page.closed_window] if unlocked_page is not None else ())}
    planned_unlocked = {r['id'] for r in rows if r.get('v3_unlocked') and not r.get('deleted')}
    deferred_wakes = preview_wakes(rows, recordings, now=datetime.now(timezone.utc)) if key == 'builder' else {}
    # One merge per pass, with all donor redirects in the survivor's batch.
    all_absorbed = [cid for row in rows for cid in row.get('_v3_absorbed', ())]
    absorption_writes = 2 * len(all_absorbed)  # Redirect and task-link marker per donor.
    if all_absorbed:
        if len(recordings) + absorption_writes + 2 > BATCH_MAX_WRITES:
            raise Conflict('request_too_large')
        planned_ids = {row['id'] for row in rows}
        if (
            key != 'builder'
            or remove
            or not set(all_absorbed) <= existing.keys() - planned_ids
            or len(all_absorbed) != len(set(all_absorbed))
        ):
            collisions.report(collisions.RACED, collisions.CONVERSATION, None, writer='plan', lane=key, phase='plan')
            raise Conflict('source_changed')
    # Replacing claims on the same recording must be atomic with removing their old windows.
    replacing_claimants = set()
    if remove:
        planned_sources = {rid for row in rows if not row.get('deleted') for rid in row.get('v3_recording_ids', ())}
        replacing_claimants = set(remove) & {
            claim['conversation_id']
            for rid in planned_sources & recordings.keys()
            for claim in recordings[rid].get('claims') or []
        }
    retired = {cid for cid, patch in retire.items() if patch.get('sync_merged_into')}

    def had(cid) -> set[str]:
        card = existing.get(cid) or {}
        card = card.get('_v3_original') or card  # A re-derive empties the list of its copy.
        return set() if card.get('deleted') else set(card.get('v3_recording_ids') or ())

    # A planned deletion alone never transfers ownership. The old card must actually go in this transaction.
    joins = {
        row['id']: (set(row.get('v3_recording_ids') or ()) & recordings.keys()) - had(row['id'])
        for row in rows
        if not row.get('deleted')
    }
    targets = Counter(rid for ids in joins.values() for rid in ids)

    def joining(batch_rows, deleting=(), final=False):
        carried = {rid for cid in deleting for rid in had(cid) if targets[rid] == 1}
        planned = {row['id'] for row in batch_rows}
        redirects = retired - planned if final else ()
        taken = set()
        for row in batch_rows:
            cid = row['id']
            new = joins.get(cid, set()) - carried
            for donor in row.get('_v3_absorbed', ()):
                new.difference_update(had(donor))
            for donor in redirects:
                if retire[donor]['sync_merged_into'] == cid and retire[donor].get('deleted'):
                    new.difference_update(had(donor))
            taken.update(new)
        return sorted(taken)

    failure_transitions = {
        r['id']: r.get('v3_process_failed') and not (existing.get(r['id']) or {}).get('v3_process_failed') for r in rows
    }

    multipart_writes = key == 'builder' and multipart_transcript_write_enabled(uid)

    def multipart_budget(row):
        # Preserve the original size quarantine when a locked inline row cannot split or its tail is too big.
        if sizes := row.get(transcript_multipart.DOCUMENT_OVERFLOW):
            field, document = sizes
            guard_sizes(field, document, f"users/{uid}/conversations/{row['id']}")
        return Conflict('v3_multipart_budget')

    def prepare(row):
        if _DEFERRED_PARTS in (existing.get(row['id']) or {}):
            # A metadata-only candidate must never publish an empty tail.
            raise Conflict('recording_decode_unavailable')
        prior = existing.get(row['id']) or {}
        stored_multipart = prior.get(transcript_multipart.PRIOR_FIELD)
        backfill_bound = multipart_backfill_bound(row) or multipart_backfill_bound(prior)
        retired_or_live_parts = stored_multipart is not None or prior.get('transcript_parts_present')
        if backfill_bound and retired_or_live_parts and not row.get('deleted'):
            raise Conflict('v3_multipart_budget')
        admit_parts = multipart_writes and not backfill_bound
        # Reuse the precise payload validated by the planner on the inline path.
        checked = row.get(CHECKED_ENCODING)
        if checked is not None:
            encoded = copy.deepcopy(checked)
            if transcript_pointer.count_reference_mismatch(uid, encoded['id'], encoded, 'builder'):
                raise Conflict('recording_decode_unavailable')
        elif admit_parts or stored_multipart is not None:
            encoded = encode_row(uid, row, prior, allow_offload=False)
        else:
            encoded = encode_row(uid, row, prior)
        if retired_or_live_parts:
            encoded['transcript_parts_present'] = True
        tracked = prior.get(transcript_part_retirement.TRACKED_FIELD)
        if tracked is not None:
            encoded[transcript_part_retirement.TRACKED_FIELD] = tracked
        if admit_parts and not row.get('deleted'):
            try:
                previous_live = transcript_part_retirement.live_ids(stored_multipart, cid=row['id'])
                if retired_or_live_parts and tracked != transcript_part_retirement.live_fingerprint(previous_live):
                    raise Conflict('v3_multipart_budget')
                candidate = transcript_multipart.prepare_write(uid, row, prior, encoded)
                following = candidate['manifest'] if candidate is not None else encoded.get('transcript_segments')
                next_live = (
                    transcript_part_retirement.live_ids(following, cid=row['id'])
                    if candidate or tracked
                    else frozenset()
                )
            except transcript_multipart.InvalidMultipartTranscript as error:
                raise multipart_budget(row) from error
            if candidate is not None:
                encoded[transcript_multipart.STAGED_FIELD] = candidate
            if candidate is not None or tracked:
                encoded[transcript_part_retirement.TRACKED_FIELD] = transcript_part_retirement.live_fingerprint(
                    next_live
                )
            retiring = previous_live - next_live
            if retiring:
                encoded[transcript_part_retirement.PLANNED_FIELD] = sorted(retiring)
        elif stored_multipart is not None and not row.get('deleted'):
            if row.get('transcript_segments') != prior.get('transcript_segments') or encoded.get(
                'data_protection_level', 'standard'
            ) != prior.get('data_protection_level', 'standard'):
                # Rollback leaves changed speech pending and the stored manifest readable.
                raise Conflict('v3_multipart_writer_disabled')
            if prior.get('_v3_multipart_parent_id') != row['id']:
                raise Conflict('source_changed')  # Read from one document, written to another.
            # The revision fence retains the same manifest on the same document. Observe only.
            transcript_pointer.count_reference_mismatch(
                uid,
                prior.get('_v3_multipart_parent_id'),
                {'transcript_segments': stored_multipart},
                'builder',
            )
            encoded[transcript_multipart.STAGED_FIELD] = {'manifest': stored_multipart, 'writes': {}}
        return encoded

    fresh_holds = [rid for rid, recording in recordings.items() if recording.get(HOLD_OWED)]
    encrypted_cache = encrypt(json.dumps(cache, default=str), uid)
    batch_reads = os.getenv('CONVERSATIONS_V3_BATCH_COMMIT_READS', 'on').strip().lower() != 'off'
    settle_enabled = terminal_settled.serving(uid)
    skip_unchanged = skip_unchanged_writes_enabled()
    written_only = key == 'builder' and experiment(TOMBSTONE_CHECK_WRITTEN_ROWS_FLAG_KEY, uid)
    photo_marker = new_row_photo_marker_enabled()
    written_rows, skipped_rows = set(), set()
    stopped = set()  # Only committed batches. The final transaction verifies their targets again.
    # Payloads are retained by reference for size-error attribution.
    staged = {}
    watch = collisions.CommitWatch(key, {**recordings, **existing}, lead=SOURCE_FENCE_FIELDS)

    @track_queue_transaction(firestore.transactional)
    def commit(tx, batch_rows, batch_prepared, final):
        if guarded:
            # A locked-closure batch runs its body at most LOCKED_BATCH_EXECUTIONS times, whatever restarts it
            # (contention, or a cold transcript pointer that run_preloaded_operation loads and replays). Each run
            # rereads the whole closure, so this is what holds the per-attempt read ceiling. A further run parks
            # before it reads anything; batches already committed stay as a committed prefix, pending stays owed.
            executions[0] += 1
            if executions[0] > LOCKED_BATCH_EXECUTIONS:
                metrics.safe_metric(lambda: logger.info('event=v3_locked_closure_executions outcome=capped'))
                raise Conflict('v3_derived_budget')
        watch.begin()  # Counts the try: the retry runs this body again after a lock abort.
        if watch.attempt > 1:
            card_trace.record_batch(uid, batch_rows, existing, watch.attempt)
        observed = {}
        batch_moved = set()
        staged.clear()
        staged['rows'] = [row for raw, row in zip(batch_rows, batch_prepared) if not raw.get('deleted')]
        staged['recordings'] = {}
        now = datetime.now(timezone.utc)
        lease_snapshot = held.get(transaction=tx)
        lease = lease_snapshot.to_dict() or {}
        watch.saw(collisions.LEASE_KEY, lease_snapshot, lease)
        watch.phase('deletion_marker')
        deletion = account_deletion_document(uid, firestore_client=client).get(transaction=tx)
        if account_deletion_marker_blocks_access(
            marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
        ):
            raise Conflict('account_deletion')
        leases.require_current_row(lease, token, now)
        watch.phase('intervals')
        recording_intervals.check_builder_evidence(uid, recordings, client, tx)
        inputs = {**recordings, **existing}
        watch.phase('documents')
        for rid, snapshot in _projection_snapshots(client, coll, tx, list(inputs), batch_reads=batch_reads):
            row = inputs[rid]
            current = snapshot.to_dict() or {} if snapshot.exists else None
            watch.saw(rid, snapshot, current)
            if rid in locking_sync and sync_landing_changed(row, current or {}):
                watch.raced(rid, row, snapshot, current)
                raise Conflict('source_changed')
            if not snapshot.exists or snapshot.update_time != row['_v3_revision']:
                if rid in existing or rid not in recordings or not speech_moved(row, current):
                    watch.raced(rid, row, snapshot, current)
                    raise Conflict('source_changed')
                batch_moved.add(rid)
            observed[rid] = current or {}
            note_stored_conversation(tx, coll.document(rid), current)
        leases.check_go_recovery(lease, observed.values())
        watch.reads_done()
        watch.phase('guards')
        absorbed = {cid: row['id'] for row in batch_rows for cid in row.get('_v3_absorbed', ())}
        touched = {*(row['id'] for row in batch_rows), *absorbed}
        patches = retire or neighbours.fitted
        if final:
            touched.update((*patches, *remove, *settle))
        planned_cards = {row['id']: row for row in batch_rows}
        retiring = set(absorbed) | (set(remove) | retired if final else set())
        if adds_original_claim(observed, batch_rows) or any(
            projection_blocked(
                observed.get(cid),
                planned_cards.get(cid),
                cid in retiring,
                patches.get(cid) if final else None,
                settle.get(cid) if final else None,
            )
            for cid in touched
        ):
            collisions.report(
                collisions.RACED, collisions.CONVERSATION, None, writer='retained_custody', lane=key, phase='guards'
            )
            raise Conflict('source_changed')
        if absorbed and merge_donors_have_tasks(uid, absorbed, firestore_client=client, transaction=tx):
            collisions.report(
                collisions.RACED, collisions.CONVERSATION, None, writer='task_links', lane=key, phase='guards'
            )
            raise Conflict('source_changed')
        if retired and merge_donors_have_tasks(uid, retired, firestore_client=client, transaction=tx):
            raise Conflict('rederive_live_donor_tasks')
        tombstones = client.collection('users').document(uid).collection('deleted_conversations')
        patched = [*absorbed, *((patches.keys() | settle.keys()) if final else ())]

        # Keep decisions local to this transaction attempt. Only the final batch clears pending.
        omitted = set()
        stopped_targets = set(stopped) if (final and stopped) else set()
        prior_rows = {
            cid: snap.to_dict() or {}
            for cid, snap in _projection_snapshots(client, coll, tx, sorted(stopped_targets), batch_reads=batch_reads)
        }

        def refuse_deleted(ids):
            pending = {
                cid
                for cid, plan in planned_cards.items()
                if any(recordings.get(rid, {}).get('v3_pending') for rid in plan.get('v3_recording_ids') or ())
            }
            ids = list(dict.fromkeys([*(ids or ()), *stopped_targets, *(taken or ()), *pending]))
            gone = set()
            for cid, marker in _projection_snapshots(client, tombstones, tx, ids, batch_reads=batch_reads):
                current = prior_rows.get(cid, taken.get(cid, observed.get(cid, {})))
                confirmed = policy.confirmed_target_deleted(current, marker)
                if cid in stopped_targets:
                    if not confirmed:
                        raise Conflict('source_changed')
                    continue
                plan = planned_cards.get(cid)
                if (
                    cid in pending
                    and plan is not None
                    and not current
                    and not marker.exists
                    and any(
                        claim.get('conversation_id') == cid
                        for rid in plan.get('v3_recording_ids') or ()
                        for claim in recordings.get(rid, {}).get('claims') or ()
                    )
                ):
                    raise Conflict('source_changed')
                if (
                    plan
                    and not confirmed
                    and (
                        (current.get('discarded') and (cid not in existing or not plan.get('discarded')))
                        or (current.get('sync_merged_into') and not plan.get('sync_merged_into'))
                    )
                ):
                    raise Conflict('target_exists')
                if (
                    confirmed
                    and key == 'builder'
                    and clear_pending
                    and cid in pending
                    and cid not in patched
                    and plan is not None
                    and not plan.get('_v3_absorbed')
                ):
                    omitted.add(cid)
                elif marker.exists or (current.get('deleted') is True and plan and not plan.get('deleted')):
                    gone.add(cid)
            if gone:
                conflict = Conflict('target_deleted')
                conflict.feeders = _deleted_feeders(gone, batch_rows, existing)
                conflict.head = _deleted_head(gone, batch_rows, existing, recordings)
                conflict.detail = _deleted_targets(gone, batch_rows, existing, recordings)
                raise conflict
            if taken.keys() - omitted:
                conflict = Conflict('target_exists')
                conflict.detail = _existing_targets(taken, batch_rows, recordings)
                raise conflict

        new_ids = sorted({r['id'] for r in batch_rows} - existing.keys())
        taken = {
            cid: snapshot.to_dict() or {}
            for cid, snapshot in _projection_snapshots(client, coll, tx, new_ids, batch_reads=batch_reads)
            if snapshot.exists
        }
        created = frozenset(new_ids)
        deleting = set()
        user = client.collection('users').document(uid)
        if final and remove:
            for cid in remove:
                # Only a backfill re-derive retires a copy, and only its own backfilled rows.
                if not (existing.get(cid) or {}).get('backfilled'):
                    raise Conflict('remove_not_backfilled')
            from database import memories

            without_tasks = {
                cid
                for cid in remove
                if not merge_donors_have_tasks(uid, [cid], firestore_client=client, transaction=tx)
            }
            if without_tasks:
                deleting = without_tasks - memories.linked_conversation_ids(
                    uid, without_tasks, firestore_client=client, transaction=tx
                )
            if replacing_claimants - deleting:
                raise Conflict('backfill_rederive_linked_claims')
        markers = _projection_snapshots(
            client, tombstones, tx, joining(batch_rows, deleting, final), batch_reads=batch_reads
        )
        deleted_sources = tuple(rid for rid, marker in markers if _blocks_source(marker, observed[rid]))
        if deleted_sources:
            conflict = Conflict('source_changed')
            conflict.deleted_sources = deleted_sources
            raise conflict
        if not written_only:
            refuse_deleted([*(row['id'] for row in batch_rows), *patched, *deleting])
        removed_parts = []
        if deleting:
            part_writes = sum(
                len(row.get(transcript_multipart.STAGED_FIELD, {}).get('writes', {}))
                + bool(row.get(transcript_part_retirement.PLANNED_FIELD))
                for row in batch_prepared
            )
            removed_parts = transcript_multipart.parts_for_removal(
                tx,
                coll,
                ((cid, observed[cid]) for cid in deleting),
                limit=max(0, BATCH_MAX_WRITES - fixed_writes - len(batch_rows) - part_writes),
            )
        retirement_updates = {}
        for prepared in batch_prepared:
            planned = prepared.get(transcript_part_retirement.PLANNED_FIELD)
            if not planned:
                continue
            cid = prepared['id']
            current = observed.get(cid) or {}
            candidate = prepared.get(transcript_multipart.STAGED_FIELD)
            following = candidate['manifest'] if candidate is not None else prepared.get('transcript_segments')
            try:
                previous_live = transcript_part_retirement.live_ids(current.get('transcript_segments'), cid=cid)
                if current.get(transcript_part_retirement.TRACKED_FIELD) != transcript_part_retirement.live_fingerprint(
                    previous_live
                ):
                    raise Conflict('source_changed')
                retiring = transcript_part_retirement.superseded(current.get('transcript_segments'), following)
                if retiring != frozenset(planned):
                    raise Conflict('source_changed')
                retirement_updates[cid] = transcript_part_retirement.plan_marker(tx, coll.document(cid), retiring)
            except transcript_multipart.InvalidMultipartTranscript as error:
                raise Conflict('v3_multipart_budget') from error
        watch.phase('privacy')
        # Filtering can mutate the encoded payload; every attempt needs its original input.
        batch_prepared = [dict(row) for row in batch_prepared]
        for row in batch_prepared:
            if transcript_multipart.STAGED_FIELD not in row:
                filter_processing_write(tx, user, row)

        def staged_row(prepared_row):
            """The document this batch would store for a planned row, and its staged multipart write."""
            row = prepared_row
            if final and row['id'] in retire:
                # A live re-derive survivor's bridge list lands with the bridges it names.
                row = {**row, **retire[row['id']]}
            # Planned settles (failure patch, unavailable preview) close here; the planner row keeps any prior stamp.
            row = terminal_settled.stamp(observed.get(row['id']) or {}, dict(row), now=now, enabled=settle_enabled)
            # Every account: when the row first got a valid title, set once by the write that brings it.
            row.update(metrics.first_title_stamp(observed.get(row['id']) or {}, row, now))
            if photo_marker and row['id'] in created:
                # This transaction proved the document absent (target_exists above), so it has no photos yet.
                row.setdefault('has_photos', False)
            for field in (PROJECTED_ORIGINAL_IDS_FIELD, session_audio_purge_jobs.UNRESOLVED_SOURCES):
                row.pop(field, None)
                if stored := (observed.get(row['id']) or {}).get(field):
                    row[field] = stored
            # Planner reads omit the task receipt. Only the transaction knows its current value.
            row.pop('action_item_refresh', None)
            current = observed.get(row['id']) or {}
            if 'action_item_refresh' in current:
                row['action_item_refresh'] = current['action_item_refresh']
            row.pop(transcript_part_retirement.PLANNED_FIELD, None)
            candidate = row.pop(transcript_multipart.STAGED_FIELD, None)
            if candidate is not None:
                row['transcript_segments'] = candidate['manifest']
                row['transcript_parts_present'] = True
            return row, candidate

        def stored_already(row):
            return (
                skip_unchanged
                and row['id'] in observed
                and write_equality.or_write(write_equality.same_conversation, uid, observed[row['id']], row)
            )

        # Experiment tombstone_check_written_rows: a planned row that is left unwritten (it equals what is
        # stored) is not looked up among the tombstones. Decided once here, with every read still ahead of
        # every write, and the loop below writes exactly the rows this decision did not skip.
        unchanged = {}
        if written_only:
            parts = set()
            for raw, prepared_row in zip(batch_rows, batch_prepared):
                if not raw.get('deleted'):
                    row, candidate = staged_row(prepared_row)
                    unchanged[row['id']] = stored_already(row)
                    if candidate is not None:
                        parts.add(row['id'])  # its transcript parts are written even when the row is not
            refuse_deleted([*(cid for cid, same in unchanged.items() if not same or cid in parts), *patched, *deleting])
        staged['omitted'] = omitted
        excluded = stopped | omitted
        live = [dict(row) for row in rows if row['id'] not in excluded] if excluded else rows
        visibility_changed = (
            visibility.reproject_after_omission(live, rows, existing, excluded, now) if excluded else set()
        )
        if visibility_changed:
            live_by_id = {row['id']: row for row in live}
            batch_ids = {row['id'] for row in batch_rows if row['id'] not in omitted}
            if visibility_changed - batch_ids:
                raise Conflict('source_changed')
            batch_rows = [live_by_id[row['id']] if row['id'] in visibility_changed else row for row in batch_rows]
            reprepared = []
            for raw, prepared_row in zip(batch_rows, batch_prepared):
                cid = raw['id']
                if cid in visibility_changed:
                    prepared_row = prepare(raw)
                    if transcript_multipart.STAGED_FIELD not in prepared_row:
                        filter_processing_write(tx, user, prepared_row)
                    unchanged.pop(cid, None)
                reprepared.append(prepared_row)
            batch_prepared = reprepared
        staged['visibility'] = {row['id']: row.get('home_hidden') for row in live if row['id'] in visibility_changed}
        wakes = deferred_wakes
        if excluded and final:
            if any(
                (moved | batch_moved).intersection(row.get('v3_recording_ids') or ())
                for row in rows
                if row['id'] in excluded
            ):
                raise Conflict('source_changed')
            if not retire:
                neighbours.refilter(live, existing, now, exclude=settle)
                patches = neighbours.fitted
            wakes = preview_wakes(live, recordings, now=now)
            neighbours.keep_pending(wakes, live, recordings, now)
        if omitted:
            batch_rows = [row for row in batch_rows if row['id'] not in omitted]
            batch_prepared = [row for row in batch_prepared if row['id'] not in omitted]
        watch.phase('commit')
        holding = _hold_owed(lease, fresh_holds, now) if final and fresh_holds else {}
        if holding:
            from database.processing_attention import record_size_quarantine

            record_size_quarantine(tx, user, fresh_holds, now)  # its reads are the last ones
        skipped_ids = set()
        skipped_patches, written = set(), set()

        def update_if_changed(ref, current, patch, *, count_row=True):
            if skip_unchanged and write_equality.or_write(write_equality.same_patch, current, patch):
                if count_row:
                    skipped_patches.add(ref.id)
                if current.get('v3_pending') is True and patch.get('v3_pending') is True:
                    stage_queue_rows(tx, 'conversations_v3', 'noop')
                return
            stage_conversation_flow(tx, current, patch)
            tx.update(ref, patch)
            if count_row:
                written.add(ref.id)

        for raw, prepared_row in zip(batch_rows, batch_prepared):
            if raw.get('deleted'):
                continue
            row, candidate = staged_row(prepared_row)
            cid = row['id']
            if candidate is not None:
                # The next batch checks exactly what this attempt published.
                prepared_row.pop(transcript_multipart.STAGED_FIELD)
                prepared_row['transcript_segments'] = row['transcript_segments']
                prepared_row['transcript_parts_present'] = True
                card_ref = coll.document(cid)
                if estimate_firestore_document_bytes(row, card_ref.path) > 900 * 1024:
                    raise multipart_budget(raw)
                parts_ref = card_ref.collection(transcript_multipart.COLLECTION)
                for part_id, payload in candidate['writes'].items():
                    # A digest names immutable encoded bytes. Repeating the same
                    # write can safely reuse a part from an earlier revision.
                    tx.set(parts_ref.document(part_id), {'blob': payload})
            if unchanged[cid] if cid in unchanged else stored_already(row):
                skipped_ids.add(cid)
                continue
            # Every staged row, after its stamps and lineage, within Firestore's hard limits before it is sent.
            if cid in retirement_updates:
                retirement_updates[cid].stage(tx)
                prepared_row.pop(transcript_part_retirement.PLANNED_FIELD, None)
            guard_staged(row, f'users/{uid}/conversations/{cid}')
            stage_conversation_flow(tx, (prior := observed.get(cid)) or {}, row)
            tx.set(coll.document(cid), row)
            recording_facts.project(tx, coll.document(cid), row, key, len(batch_rows), BATCH_MAX_WRITES, previous=prior)
            written.add(cid)
        for cid, survivor in absorbed.items():
            stage_conversation_flow(tx, observed.get(cid) or {}, {'summary_due_at': None})
            tx.update(
                coll.document(cid),
                {
                    'deleted': True,
                    'discarded': True,
                    'home_hidden': True,
                    home_visibility_index.FIELD: False,
                    'summary_due_at': None,
                    'sync_merged_into': survivor,
                    'v3_claims_transferred_to': survivor,
                    'v3_refined': True,
                    'sync_content_revision': int(existing[cid].get('sync_content_revision') or 0) + 1,
                },
            )
            tx.set(removal_ref(user, cid), {'absorbed_by_refinement': True})
            written.add(cid)
        for part in removed_parts:
            tx.delete(part)
        if final:
            for cid, patch in settle.items():
                tx.update(coll.document(cid), home_visibility_index.stamp(patch, observed[cid]))
            for cid in sorted(deleting):
                tx.set(removal_ref(user, cid), {'removed_by_backfill_rederive': True})
                tx.delete(coll.document(cid))
                written.add(cid)
            planned_ids = {r['id'] for r in batch_rows}
            for cid, patch in patches.items():
                if cid not in planned_ids:
                    update_if_changed(coll.document(cid), observed.get(cid, {}), patch)
                if cid in retired:
                    tx.set(removal_ref(user, cid), {'retired_by_repair': True})
        replaced = (
            {r['id'] for r in batch_rows} | set(absorbed) | deleting | (retired | settle.keys() if final else set())
        )
        rows_by_id = {row['id']: row for row in live if row.get('id')}
        stood_aside = 0
        for rid, recording in recordings.items():
            if recording.get(policy.OWNER_DELETED) or observed[rid].get(policy.OWNER_DELETED):
                if patch := _leave_queue(observed[rid]):
                    update_if_changed(coll.document(rid), observed[rid], patch)
                continue
            if (
                recording.get('deleted')
                or recording.get('sync_merged_into')
                or (key == 'builder' and clear_pending and bounded_pending_enabled() and recording.get('discarded'))
            ):
                update_if_changed(coll.document(rid), observed[rid], TERMINAL_PENDING_CLEAR)
                continue
            if recording.get('discarded'):
                continue  # Existing custody is retained even when terminal cleanup is disabled.
            hold_patch = {}
            if key == 'builder' and final and clear_pending and settle_older_enabled(uid):
                # The settlement deadline an older stretch waits for is stored, so the wait survives a pass that
                # no longer loads the newer speech; a planned or released source clears it.
                deadline = recording.get(SETTLE_UNTIL)
                if deadline != observed[rid].get(policy.SETTLE_UNTIL_FIELD):
                    hold_patch[policy.SETTLE_UNTIL_FIELD] = deadline
            if rid in batch_moved or rid in moved:
                # Merge onto the re-read document; never write the stale snapshot's view of a live source.
                claims = [c for c in observed[rid].get('claims') or [] if c['conversation_id'] not in replaced]
                for row in batch_rows:
                    if rid not in row.get('v3_recording_ids', []) or row.get('deleted'):
                        continue
                    spans = row.get('_v3_claims', {}).get(
                        rid, [{'start': row['started_at'], 'end': row['finished_at']}]
                    )
                    claims.extend({'conversation_id': row['id'], **span} for span in spans)
                if original_claims_changed(observed[rid], claims):
                    raise Conflict('source_changed')
                # The new speech is still owed to the next pass; leave purge decisions to that pass.
                update = {
                    **(hold_patch if hold_patch.get(policy.SETTLE_UNTIL_FIELD) is not None else {}),
                    'claims': unique_claims(claims),
                    'v3_pending': True,
                    'v3_pending_since': observed[rid].get('v3_pending_since')
                    or recording.get('v3_pending_since')
                    or datetime.now(timezone.utc),
                }
                if recording.get(SIZE_HELD):
                    # Held for size: its claims only, as below.
                    update = {'claims': update['claims']}
                if not recording.get('_v3_rederive_live'):
                    update.update(
                        _source_quarantine_patch(recording, observed[rid], update['claims'], rows_by_id, existing)
                    )
                conversation_headroom.make_space(tx, coll.document(rid), uid, observed[rid], update, lane=key)
                staged['recordings'][rid] = (observed[rid], update)
                stood_aside += guard_patch(observed[rid], update, f'users/{uid}/conversations/{rid}')
                update_if_changed(coll.document(rid), observed[rid], update)
                continue
            stopped_ids = []
            if excluded:
                stopped_ids = [
                    row['id'] for row in rows if row['id'] in excluded and rid in (row.get('v3_recording_ids') or ())
                ]
            claims = [c for c in recording.get('claims') or [] if c['conversation_id'] not in replaced]
            for row in batch_rows:
                if rid not in row.get('v3_recording_ids', []) or row.get('deleted'):
                    continue
                spans = row.get('_v3_claims', {}).get(rid, [{'start': row['started_at'], 'end': row['finished_at']}])
                claims.extend({'conversation_id': row['id'], **span} for span in spans)
            # Identical copies (left by an earlier duplicate plan) collapse, so a bloated source shrinks
            # on its next commit instead of failing every pass at the document limit.
            claims = unique_claims(claims)
            if original_claims_changed(observed[rid], claims):
                raise Conflict('source_changed')
            wake_at = wakes.get(rid) if final or not clear_pending else None
            existing_pending_at = recording.get('v3_pending_since')
            if not clear_pending and wake_at is not None and recording.get('v3_pending'):
                wake_at = min(wake_at, existing_pending_at or wake_at)
            update = {
                **hold_patch,
                'claims': claims,
                # A backfill conversion hides its donor as a recording in the first batch; until the
                # final batch commits, it keeps a durable obligation so an interrupted run is rebuilt
                # by the ordinary builder (backfill's loader skips recordings).
                'v3_pending': (
                    rid in wakes
                    if final and clear_pending
                    else bool(wake_at or recording.get('v3_pending') or (recording.get('_v3_derive') and not final))
                ),
                'v3_pending_since': (
                    wake_at
                    if final and clear_pending
                    else wake_at
                    or existing_pending_at
                    or (datetime.now(timezone.utc) if recording.get('_v3_derive') and not final else None)
                ),
                'v3_audio_purge_pending': bool(recording.get('deleted_spans'))
                and final
                and clear_pending
                and not claims
                and not recording.get('_v3_derive')
                and not recording.get('v3_backfill_run')
                and recording.get('status') == 'completed',
                **(backfill_conversion(recording) if recording.get('_v3_derive') else {}),
            }
            if recording.get('_v3_rederive_live'):
                # A live re-derive loads only settled sources (never pending) and changes nothing but their
                # claims: it never arms or cancels an audio purge, so undo can restore every row it touched.
                update = {'claims': claims}
            elif recording.get(SIZE_HELD):
                # Held for size (freeze_size_held): the plan saw only its claimed lines, so it cannot say the
                # recording is done. It stays owed with its stored pending and purge fields, and its claims change
                # only as the rows it already feeds change. Unchanged claims write nothing to the full document.
                update = {'claims': claims}
            if stopped_ids and not recording.get(SIZE_HELD):
                # Preserve custody. Only living windows may replace their own claims.
                update.pop('v3_audio_purge_pending', None)
                if claims == unique_claims(recording.get('claims') or []):
                    update.pop('claims', None)
                if final and observed[rid].get('v3_pending'):
                    update['v3_target_deleted'] = stopped_ids
            elif not recording.get('_v3_rederive_live'):
                update.update(_source_quarantine_patch(recording, observed.get(rid), claims, rows_by_id, existing))
            conversation_headroom.make_space(tx, coll.document(rid), uid, observed[rid], update, lane=key)
            staged['recordings'][rid] = (observed.get(rid) or {}, update)
            stood_aside += guard_patch(observed[rid], update, f'users/{uid}/conversations/{rid}')
            update_if_changed(coll.document(rid), observed[rid], update)
        if stood_aside:
            # Sources Firestore already stores over the size estimate (#27655): their claim updates go to
            # Firestore to judge instead of parking the owner on the estimate. Counted per attempt.
            record_fallback(
                component='conversations_v3',
                from_mode='size_estimate',
                to_mode='firestore_limit',
                reason='document_size_limit',
                outcome='recovered',
                log=logger,
            )
        lease_update = {
            **({'v3_blocked_count': 0, 'v3_backoff_until': None, 'v3_blocked_reason': None} if final else {}),
            **holding,
            'outline_cache': encrypted_cache,
            'open_id': (
                open_ids[0]
                if open_ids and open_ids[0] not in excluded
                else (lease.get('open_id') if lease.get('open_id') not in dropped | excluded else None)
            ),
        }
        if final and bounded_pending_limit is not None:
            remembered_limit = bounded_pending_limit if bounded_pending_limit < 32 else None
            if lease.get('v3_bounded_pending_limit') != remembered_limit:
                lease_update['v3_bounded_pending_limit'] = remembered_limit
        lease_update.update(
            _unlocked_lease_update(
                lease, batch_rows, planned_unlocked - excluded, unlocked_page, key, clear_pending, final
            )
        )
        if skip_unchanged and write_equality.or_write(
            write_equality.same_outline_cache, uid, lease.get('outline_cache'), encrypted_cache
        ):
            lease_update['outline_cache'] = lease['outline_cache']
        lease_update['outline_cache'] = outline_cache_storage.fit(
            uid,
            cache,
            lease_update['outline_cache'],
            {**lease, **lease_update},
            f'users/{uid}/conversation_v3_leases/{key}',
        )
        staged['lease'] = (lease, lease_update)
        update_if_changed(held, lease, lease_update, count_row=False)
        return observed, batch_moved, batch_prepared, skipped_ids, written, skipped_ids | skipped_patches, deleting

    fixed = fixed_write_bytes(recordings, rows, encrypted_cache)
    fixed += _encoded_bytes(settle) if settle else 0
    fixed_writes = len(recordings) + 2 * len(remove) + absorption_writes + len(retire) + len(retired) + len(settle) + 1
    fixed_writes += len(fresh_holds)

    def partition(prepared_rows):
        return partition_rows(
            rows,
            prepared_rows,
            fixed=fixed,
            fixed_writes=fixed_writes,
            max_writes=BATCH_MAX_WRITES,
            max_bytes=BATCH_WRITE_BYTES,
            row_bytes=BATCH_ROW_BYTES,
            max_pointers=MAX_PRELOAD_DOCUMENTS,
            removals=bool(retired or remove),
            settle=bool(settle),
            replacing_claimants=replacing_claimants,
            neighbours=neighbours,
        )

    heavy = _past_origin_bound(uid, existing, key=key)
    executions = [0]
    if heavy:
        # Each batch rereads the whole closure: a locked-closure commit may not buy an unbounded one. Decide the cap,
        # and the partition's own refusals (settle, replacing claimants), before anything is uploaded: a rejected
        # attempt must leave no lake copy of user content that no row references (custody). Preparation runs once,
        # with uploads deferred: offload_or_inline applies its exact admission and inline-threshold test, and a row
        # it would offload carries a stand-in pointer at least as large as the real one, so the partition below has
        # exactly the real pointer count and never fewer batches. Park on the derived budget before any upload or
        # transaction, so nothing is written and pending stays owed.
        with transcript_pointer.deferred_offloads() as deferred:
            prepared = [prepare(row) for row in rows]
        estimated = len(partition(prepared))
        if estimated > LOCKED_MAX_BATCHES:
            metrics.safe_metric(lambda: logger.info('event=v3_locked_closure_batches batches=%d', estimated))
            raise LockedBatchCap('v3_derived_budget')
        transcript_pointer.upload_deferred(deferred, prepared)
    else:
        prepared = [prepare(row) for row in rows]
    # Charge pointer preloads to the listed owner even inside the origin bound.
    guarded = heavy or (
        _locked_allowance(uid, key=key) != (0, 0)
        and any(isinstance(row.get('transcript_segments'), dict) for row in prepared)
    )
    batches = partition(prepared)
    neighbours.keep_pending(deferred_wakes, rows, recordings, datetime.now(timezone.utc))
    if heavy and len(batches) > LOCKED_MAX_BATCHES:
        # Backstop, unreachable while the stand-ins bound the real pointers (a real pointer is never larger). If it
        # ever fires, this attempt's uploads already exist and stay for the lake's orphan janitor (SCA-4941).
        metrics.safe_metric(lambda: logger.info('event=v3_locked_closure_batches backstop batches=%d', len(batches)))
        raise LockedBatchCap('v3_derived_budget')
    for index, batch in enumerate(batches):
        batch_rows, batch_prepared, final = [r for r, _ in batch], [r for _, r in batch], index == len(batches) - 1
        try:
            if index and commit_lease_renewal_enabled():
                # The caller renewed the pass's lease (builder, or backfill-builder for a derive pass) once
                # before the commit. Each later batch renews it again, so a multi-batch commit cannot outlive
                # the lease after writing a prefix. CONVERSATIONS_V3_COMMIT_LEASE_RENEWAL=off restores one renewal.
                leases.renew(uid, key, token, firestore_client=client)
            watch.reset()
            if guarded:
                executions[0] = 0
                _preload_batch_pointers(uid, batch_prepared)

            def execute():
                # Main's retry: up to three fresh transactions with a jittered wait (SCA-2918).
                return run_preloaded_transaction_with_contention_retry(
                    client, commit, batch_rows, batch_prepared, final
                )

            if key == 'builder':
                # The live builder's commit is timed and the cost of its lock retries counted
                # (database/conversations_v3_commit_cost.py). The transaction and its retries are unchanged.
                result = commit_cost.run(
                    execute,
                    reads_per_attempt=2 + len(recordings) + len(existing) + len(batch_rows) + len(joining(batch_rows)),
                    attempts=lambda: watch.attempt,
                )
            else:
                result = execute()
            observed, batch_moved, committed_prepared, skipped_ids, written, skipped, deleting = result
            stopped.update(staged['omitted'])
            if staged.get('visibility'):
                for row in rows:
                    if row['id'] in staged['visibility']:
                        row['home_hidden'] = staged['visibility'][row['id']]
            if final and stopped:
                metrics.safe_metric(lambda: metrics.TARGET_DELETED.inc(len(stopped)))
            card_trace.record_batch(uid, batch_rows, existing, watch.attempt, written=written, skipped=skipped_ids)
            report_written(batch_rows, written)
        except Conflict as conflict:
            if conflict.deleted_sources:
                _set_aside_deleted(client, uid, conflict.deleted_sources)
            raise
        except Exception as error:
            # Contention has already gone through the transaction wrapper. Reschedule other interval read failures.
            if watch.at == 'intervals' and isinstance(error, recording_intervals.READ_ERRORS):
                raise Conflict('source_changed') from error
            watch.failed(error, client, coll, held)
            if isinstance(error, InvalidArgument) and firestore_size_limit(error):
                metrics.safe_metric(lambda: log_largest_write(staged, batch=index, batches=len(batches)))
            metrics.safe_metric(
                lambda: logger.warning(
                    'event=v3_reconcile stage=projection_commit outcome=%s trace_id=%s batch=%d batches=%d',
                    firestore_failure_reason(error),
                    request_log_trace_id(),
                    index,
                    len(batches),
                )
            )
            raise
        moved.update(batch_moved)
        written_rows.update(written)
        skipped_rows.update(skipped)
        if removed_ids is not None:
            removed_ids.update(deleting)

        for row, _encoded in batch:
            if row['id'] not in stopped and failure_transitions[row['id']]:
                metrics.safe_metric(lambda row=row: metrics.terminal_failure(row.get('v3_process_failure_reason')))
                summary_auto_retry_arm.arm_after_commit(uid, row, firestore_client=client)
        if index != len(batches) - 1:
            # Read back after our commit. The next transaction fences external changes.
            # Pending stays set until the final batch, so an interrupted prefix self-heals.
            for rid in recordings:
                snapshot = coll.document(rid).get()
                current = snapshot.to_dict() or {}
                # The Home feed hook stamps every conversation write at Commit (COMMIT_STAMPED_FIELDS); those
                # stamps are our own write, not an external change.
                owned = {
                    'claims',
                    'v3_pending',
                    'v3_pending_since',
                    'v3_audio_purge_pending',
                    'backfill_superseded',
                    QUARANTINE_FIELD,
                    QUARANTINE_EXPIRES_FIELD,
                    QUARANTINE_HOLD_FIELD,
                    'home_hidden_reason',
                    *COMMIT_STAMPED_FIELDS,
                }
                if recordings[rid].get('_v3_derive'):
                    # Our own committed conversion, not an external change.
                    owned |= {'recording', home_visibility_index.FIELD, 'v3_backfill_run', 'v3_backfill_prior'}
                patch = staged['recordings'].get(rid, ({}, {}))[1]
                changed = conversation_headroom.unexpected_changes(observed[rid], current, owned, patch)
                if changed:
                    # Claims are ours between batches; any other protected change still conflicts.
                    fence = recordings[rid].get('_v3_fence')
                    if fence is None or not speech_moved(
                        {**recordings[rid], '_v3_fence': {**fence, 'claims': current.get('claims')}}, current
                    ):
                        metrics.safe_metric(
                            lambda: logger.warning(
                                'v3 projection readback changed kind=recording batch=%d fields=%s',
                                index,
                                changed[:8],
                            )
                        )
                        collisions.report(
                            collisions.RACED,
                            collisions.RECORDING_ROW,
                            changed,
                            lane=key,
                            phase='readback',
                            update_time=snapshot.update_time,
                        )
                        raise Conflict('source_changed')
                    moved.add(rid)
                else:
                    recording_intervals.advance_evidence(recordings, rid, patch)
                recordings[rid] = {
                    **recordings[rid],
                    'claims': current.get('claims') or [],
                    '_v3_revision': snapshot.update_time,
                    collisions.FIELDS_KEY: collisions.fingerprint(current),
                    **({'_v3_fence': source_fence(current)} if recordings[rid].get('_v3_fence') is not None else {}),
                }
            kept = (raw for raw, _ in batch if raw['id'] not in stopped)
            for raw, encoded in zip(kept, committed_prepared):
                if raw['id'] in skipped_ids:
                    continue  # The next batch fences this row at its original revision.
                snapshot = coll.document(raw['id']).get()
                if snapshot.exists:
                    current = snapshot.to_dict() or {}
                    changed = sorted(
                        k for k, value in encoded.items() if k not in COMMIT_STAMPED_FIELDS and current.get(k) != value
                    )
                    if changed:
                        metrics.safe_metric(
                            lambda: logger.warning(
                                'v3 projection readback changed kind=derived_row batch=%d fields=%s',
                                index,
                                changed[:8],
                            )
                        )
                        collisions.report(
                            collisions.RACED,
                            collisions.doc_kind(current),
                            changed,
                            lane=key,
                            phase='readback',
                            update_time=snapshot.update_time,
                        )
                        raise Conflict('source_changed')
                    existing[raw['id']] = {
                        **raw,
                        '_v3_revision': snapshot.update_time,
                        collisions.FIELDS_KEY: collisions.fingerprint(current),
                    }
    if stopped:
        # Downstream summary dispatch and visibility reporting see only committed windows.
        rows[:] = [row for row in rows if row['id'] not in stopped]
    metrics.projection_writes('commit_projection', len(written_rows), len(skipped_rows - written_rows))
    return moved


# Fields the backfill conversion (and the claim/purge machinery that follows it) may write on a
# legacy donor. Their original values are kept on the donor so undo restores it exactly.
BACKFILL_TRACKED = (
    'recording',
    'claims',
    'v3_pending',
    'v3_pending_since',
    'v3_audio_purge_pending',
    'v3_audio_purge_retry_after',
    'v3_audio_purge_attempts',
    'backfill_superseded',
    'deleted_spans',
    'v3_backfill_deleted_copies',
)
BACKFILL_SOURCES = frozenset({'omi', 'phone'})
# Metadata page for planning an owner's window; a larger window is refused, never truncated.
BACKFILL_WINDOW_MAX = 10000
# Documents one undo transaction reads: the lease and run, each donor, and per copy the row, its
# tombstone and its notes lease. Kept within Firestore's 500 per-transaction bound.
UNDO_GROUP_MAX = 500


def backfill_legacy_source(raw):
    """A completed legacy pendant/phone conversation the v3 backfill may re-derive."""
    return bool(
        raw.get('source') in BACKFILL_SOURCES
        and raw.get('status') == 'completed'
        and raw.get('started_at')
        and raw.get('data_protection_level') != 'private'
        and not any(
            raw.get(k)
            # Discarded rows stay discarded and imported rows were never pendant capture (live never
            # converts them either); re-deriving them would surface hidden or foreign history on Home.
            for k in (
                'recording',
                'v3_derived',
                'deleted',
                'discarded',
                'imported',
                'sync_merged_into',
                'is_locked',
                'v3_backfill_run',
            )
        )
    )


def legacy_manual_end(raw):
    """Legacy rows keep the trigger that closed them only in their relevance audit record."""
    decision = raw.get('relevance_decision')
    return isinstance(decision, dict) and decision.get('trigger') == 'client_finalize'


def backfill_conversion(recording):
    """Source patch for a backfill donor: hidden as a recording, its notes and summary untouched."""
    patch = {'recording': True, 'backfill_superseded': True, 'v3_backfill_run': recording['_v3_backfill_run']}
    if '_v3_backfill_prior' in recording:
        patch['v3_backfill_prior'] = recording['_v3_backfill_prior']
    return home_visibility_index.stamp(patch)


def _rederive_prior(row):
    """A previously derived backfill row offered to the planner as an open window with the same id.

    The planner then rebuilds its boundaries, text and notes from the sources (an id is reused, never
    deleted and recreated); edits made to the backfilled copy are not retained.
    """
    return {
        **row,
        'status': 'in_progress',
        'structured': {},
        'summary_covers_through': None,
        'title_locked': False,
        'manual_end': False,
        'discarded': False,
        'v3_rewrites': 0,
        'v3_process_attempts': 0,
        'v3_process_fingerprint': None,
        PROCESS_STARTED_FIELD: None,
        'v3_process_failed': False,
        'v3_process_failure_reason': None,
        'v3_notes_written': False,
        # The rebuilt window decides its own notes obligation; a stale marker never rides along.
        'v3_process_pending': False,
        'v3_backfill_process_pending': False,
        # A fresh notes retry budget for the rebuilt window.
        'v3_backfill_attempts': 0,
    }


@transcript_multipart.bounded_read_attempt
def load_derive(uid, *, since, until, run_id, rederive=False, firestore_client=None):
    """One planned backfill partition: legacy donors, this run's converted donors and derived rows.

    The operator plans partitions at five-minute silence gaps, so a stretch never spans two loads.
    Overflow is a blocked partition, never a partial conversion. Unreadable or private legacy rows
    stay ordinary visible conversations.
    """
    client = firestore_client or get_firestore_client()
    # The marker lives on the data plane; the default resolver pins it (never the conversations client).
    # Fresh: this load gates sending the owner's transcript to the outline model.
    if account_deletion_blocks_user_work(uid, fresh=True):
        raise Conflict('account_deletion')
    snapshots = list(
        user_conversations(client, uid)
        .where(filter=FieldFilter('started_at', '>=', since))
        .where(filter=FieldFilter('started_at', '<', until))
        .order_by('started_at')
        .limit(LIMIT + 1)
        .stream()
    )
    if len(snapshots) > LIMIT:
        raise Conflict('backfill_partition_budget')

    def ours(raw):
        return bool(raw.get('v3_backfill_run')) and (rederive or raw.get('v3_backfill_run') == run_id)

    recordings, existing = {}, {}
    parked, claimed = set(), set()
    for snapshot in snapshots:
        raw = snapshot.to_dict() or {}
        if raw.get('deleted'):
            continue
        if raw.get(policy.OWNER_DELETED) and not raw.get('recording'):
            continue
        if backfill_legacy_source(raw) and not rederive:
            row = recording_input(uid, snapshot)
            if row is None or row.get('_v3_unreadable'):
                continue
            recordings[snapshot.id] = {
                **row,
                'recording': True,
                '_v3_derive': True,
                '_v3_backfill_run': run_id,
                '_v3_backfill_prior': {k: raw[k] for k in BACKFILL_TRACKED if k in raw},
                **({'v3_manual_end': True} if legacy_manual_end(raw) else {}),
            }
        elif raw.get('recording') and not raw.get('v3_derived') and ours(raw):
            # A donor this run (or, re-deriving, any run) already converted: resume or rebuild it.
            row = raw if raw.get(policy.OWNER_DELETED) else recording_input(uid, snapshot)
            if row and row.get(policy.OWNER_DELETED):
                parked.add(snapshot.id)
                claimed.update(c.get('conversation_id') for c in raw.get('claims') or ())
                continue
            if row is None or row.get('_v3_unreadable'):
                # Its copies are loaded below; planning without it would retire them and leave the
                # donor hidden with nothing on Home. Block until it reads again.
                raise Conflict('backfill_source_unreadable')
            recordings[snapshot.id] = {
                **row,
                '_v3_derive': True,
                '_v3_backfill_run': raw['v3_backfill_run'],
                **({'v3_manual_end': True} if legacy_manual_end(raw) else {}),
            }
        elif raw.get('v3_derived') and raw.get('backfilled') and ours(raw):
            row = decode_row(uid, snapshot)
            if row:
                existing[row['id']] = _rederive_prior(row) if rederive else row
    # Re-deriving without a parked donor could retire or overwrite its published copies.
    if parked and (claimed & existing.keys() or any(parked & _direct_documents(row) for row in existing.values())):
        raise Conflict('backfill_source_unreadable')
    state = leases.lease_ref(client, uid, BACKFILL_LEASE).get().to_dict() or {}
    cache = json.loads(decrypt(state['outline_cache'], uid)) if state.get('outline_cache') else []
    return recordings, existing, cache


def backfill_window_metadata(uid, since, until, *, firestore_client=None):
    """Metadata only (no transcript decode) for planning an owner's window; refuses a truncated read."""
    client = firestore_client or get_firestore_client()
    snapshots = list(
        user_conversations(client, uid)
        .where(filter=FieldFilter('started_at', '>=', since))
        .where(filter=FieldFilter('started_at', '<', until))
        .order_by('started_at')
        .select(
            [
                'source',
                'status',
                'started_at',
                'finished_at',
                'recording',
                'v3_derived',
                'backfilled',
                'deleted',
                'discarded',
                'imported',
                'sync_merged_into',
                'is_locked',
                'data_protection_level',
                'v3_backfill_run',
                'home_hidden',
                'v3_rederive_live_run',
            ]
        )
        .limit(BACKFILL_WINDOW_MAX + 1)
        .stream()
    )
    if len(snapshots) > BACKFILL_WINDOW_MAX:
        raise Conflict('backfill_window_budget')
    return [{**(snapshot.to_dict() or {}), 'id': snapshot.id} for snapshot in snapshots]


def pending_backfill_processing(uid, *, after=None, deadline=float('inf'), firestore_client=None):
    """Read one backfill page and its next cursor. None means the budget expired."""
    if time.monotonic() >= deadline:
        return None
    client = firestore_client or get_firestore_client()
    conversations = user_conversations(client, uid)
    query = conversations.where(filter=FieldFilter('v3_backfill_process_pending', '==', True))
    if after is not None:
        query = query.order_by('__name__').start_after({'__name__': conversations.document(after)})
    timeout = min(60.0, deadline - time.monotonic())
    if timeout <= 0:
        return None
    rows = []
    tail = None
    size = 0
    try:
        for snapshot in query.limit(LIMIT).stream(timeout=timeout, retry=None):
            if time.monotonic() >= deadline:
                return None
            raw = snapshot.to_dict() or {}
            if python_owns_finalization(raw):
                row = decode_row(uid, snapshot, data=raw)
            else:
                # Foreign debt only needs an ownership marker for discovery.
                row = {key: raw[key] for key in (ENGINE_FIELD, EPOCH_FIELD) if key in raw}
            if row:
                rows.append(row)
            tail = snapshot.id
            size += 1
    except DeadlineExceeded:
        return None
    return rows, tail if size == LIMIT else None


def backfill_run_documents(uid, run_id, *, firestore_client=None):
    """Every document one backfill run stamped: converted donors and derived rows (ids and flags only)."""
    client = firestore_client or get_firestore_client()
    query = (
        user_conversations(client, uid)
        .where(filter=FieldFilter('v3_backfill_run', '==', run_id))
        .select(
            [
                'v3_derived',
                'backfilled',
                'recording',
                'claims',
                'deleted_spans',
                'v3_backfill_prior',
                'v3_recording_ids',
                'v3_backfill_deleted_copies',
            ]
        )
    )
    return [{**(doc.to_dict() or {}), 'id': doc.id} for doc in query.stream()]


def deleted_after_backfill(donor):
    """The owner deleted a backfilled copy of this donor: restoring it would resurrect what they deleted.

    A delete records the copy's interval in the donor's deleted_spans (keyed by the copy id); spans the
    donor already had before the run are not the owner's post-backfill deletion. A donor with no claim
    but no new span (its copy never committed, or a re-derive retired it) is not a deletion.
    """
    if donor.get('v3_backfill_deleted_copies'):
        return True
    prior = donor.get('v3_backfill_prior') or {}
    before = {s.get('conversation_id') for s in prior.get('deleted_spans') or []}
    return any(s.get('conversation_id') not in before for s in donor.get('deleted_spans') or [])


def deleted_copy_ids(uid, ids, *, firestore_client=None):
    """Copy ids that now have a deletion tombstone (ids and existence only)."""
    client = firestore_client or get_firestore_client()
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    return [cid for cid in ids if tombstones.document(cid).get().exists]


def undo_backfill_group(uid, token, donor_ids, row_ids, *, run_id, firestore_client=None):
    """Undo one connected group of a run in one transaction: restore its donors exactly, remove its copies.

    A group is every donor and copy linked by claims, so it either goes back to legacy whole or stays
    v3 whole. It stays when the owner deleted any copy in it (a tombstone for a copy id, or a donor
    deleted span added after the run); its copies' owed backfill notes move to the live marker so
    they are still written. The tombstones are read inside the transaction, so a deletion racing undo
    either lands first (the group stays) or retries after the copies are gone. A group whose copy
    also holds a recording outside the group or is stamped with another run stays too: 'kept_live'. Returns
    (outcome, donors restored or kept, rows removed). The run ledger's undo progress
    (totals and removed copy ids) is written in the same transaction, so a crash never loses it.
    """
    if 2 + len(donor_ids) + 3 * len(row_ids) > UNDO_GROUP_MAX:
        # Partitions cap loaded documents (LIMIT), so a group stays far below the transaction write
        # limit; anything larger is refused whole rather than undone across transactions.
        raise Conflict('undo_group_too_large')
    client = firestore_client or get_firestore_client()
    coll = user_conversations(client, uid)
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    held = leases.lease_ref(client, uid, BACKFILL_LEASE)
    from database import conversations_v3_backfill_runs as runs

    ledger = runs.run_ref(client, uid, run_id)

    @firestore.transactional
    def undo(tx):
        lease = held.get(transaction=tx).to_dict() or {}
        run = ledger.get(transaction=tx)
        donors = [(cid, coll.document(cid).get(transaction=tx)) for cid in donor_ids]
        rows = [(cid, coll.document(cid).get(transaction=tx)) for cid in row_ids]
        deleted = [tombstones.document(cid).get(transaction=tx).exists for cid in row_ids]
        notes = [leases.lease_ref(client, uid, 'summary-' + cid).get(transaction=tx).to_dict() or {} for cid in row_ids]
        now = datetime.now(timezone.utc)
        if lease.get('token') != token or not lease.get('until') or lease['until'] <= now:
            raise Conflict('lease_lost')
        if any(n.get('token') and n.get('until') and n['until'] > now for n in notes):
            # A notes write started on a copy after undo's first check: never delete under it.
            raise Conflict('notes_in_flight')
        donor_rows = [(cid, snapshot.to_dict() or {}) for cid, snapshot in donors if snapshot.exists]
        converted = [
            (cid, row) for cid, row in donor_rows if not row.get('v3_derived') and row.get('v3_backfill_run') == run_id
        ]
        copies = [(cid, snapshot.to_dict() or {}) for cid, snapshot in rows]
        foreign = any(row.get('v3_backfill_run') not in (None, run_id) for _, row in donor_rows + copies)
        group = set(donor_ids)
        # A live pass after the run carries the run tag onto a window that also holds live recordings
        # (service.reconcile): deleting that copy would delete live capture, so the group stays v3.
        # Any recording outside the group counts, a donor of another run included. A group that is
        # also an owner deletion is reported as 'kept' (the deletion reason wins).
        live = any(
            rid not in group
            for _, snapshot in rows
            if snapshot.exists
            for rid in (snapshot.to_dict() or {}).get('v3_recording_ids') or []
        )
        owner_deleted = any(deleted) or any(deleted_after_backfill(row) for _, row in converted)
        if live or foreign or owner_deleted:
            for (cid, row), gone in zip(copies, deleted):
                if row.get('v3_backfill_run') != run_id:
                    continue
                if row.get('v3_backfill_process_pending'):
                    # A copy the owner deleted never goes to the notes model; the others still get notes.
                    patch = {'v3_backfill_process_pending': False, 'v3_process_pending': not gone}
                    tx.update(coll.document(cid), patch)
                elif gone and row.get('v3_process_pending'):
                    tx.update(coll.document(cid), {'v3_process_pending': False})
            return ('kept' if owner_deleted else 'kept_live'), len(converted), 0
        removable = [
            (cid, row)
            for cid, row in copies
            if row.get('v3_derived') and row.get('backfilled') and row.get('v3_backfill_run') == run_id
        ]
        removed_parts = transcript_multipart.parts_for_removal(
            tx,
            coll,
            removable,
            limit=max(0, UNDO_GROUP_MAX - 2 - len(donor_ids) - 3 * len(row_ids)),
        )
        for cid, row in converted:
            prior = row.get('v3_backfill_prior')
            if not isinstance(prior, dict):
                raise Conflict('backfill_prior_missing')
            patch = {k: prior[k] if k in prior else firestore.DELETE_FIELD for k in BACKFILL_TRACKED}
            patch.update(v3_backfill_run=firestore.DELETE_FIELD, v3_backfill_prior=firestore.DELETE_FIELD)
            tx.update(coll.document(cid), home_visibility_index.stamp(patch, row))
        for part in removed_parts:
            tx.delete(part)
        removed = []
        # Only this backfill's copies; never a live row.
        for cid, _ in removable:
            tx.delete(coll.document(cid))
            removed.append(cid)
        if run.exists:
            progress = (run.to_dict() or {}).get('undo_progress') or {}
            tx.update(
                ledger,
                {
                    'undo_progress': {
                        'donors_restored': int(progress.get('donors_restored') or 0) + len(converted),
                        'rows_removed': int(progress.get('rows_removed') or 0) + len(removed),
                        'removed_ids': list(progress.get('removed_ids') or []) + removed,
                    }
                },
            )
        return 'undone', len(converted), len(removed)

    return undo(client.transaction())


# Batch intakes keyed to the recording (wal_duplicate_<file>, wal_duplicate_terminal_<job>)
# are owed erasure before the blobs go: 'inline' runs purge_batch_owner in the sweep,
# 'armed' means a conversation_batch_purge_jobs obligation was written with this marker.
AUDIO_PURGE_INTAKES_FIELD = 'v3_audio_purge_intakes'
# A merge target's retained donors, kept from the custody clear until the blob erase runs.
AUDIO_PURGE_DONORS_FIELD = 'v3_audio_purge_source_ids'
# Recordings merged into this one that hold audio saved for a Go Batch session, whose chunks are erased with it.
# Kept like the donors.
AUDIO_PURGE_GO_SOURCES_FIELD = 'v3_audio_purge_go_source_ids'
# Merged sources one claim transaction writes to. Each takes at most three writes (a Go notice, its server
# timestamp and the mark), which leaves 200 of Firestore's 500 for the recording, its 16 donors at most and the
# rows of its deleted cards.
AUDIO_PURGE_SOURCE_BATCH = 100


def _custody_clear(row):
    """Delete each AUDIO_PURGE_CUSTODY_FIELDS field present on ``row``.

    Keys are spelled out rather than generated so the terminal-writer ratchet
    can see this patch never carries ``status``.
    """
    clear = {
        ORIGINAL_FIELD: firestore.DELETE_FIELD,
        ORIGINAL_IDS_FIELD: firestore.DELETE_FIELD,
        PROJECTED_ORIGINAL_IDS_FIELD: firestore.DELETE_FIELD,
        DEVICE_ORIGINAL_FIELD: firestore.DELETE_FIELD,
        DEVICE_ORIGINAL_IDS_FIELD: firestore.DELETE_FIELD,
        SETTLED_FIELD: firestore.DELETE_FIELD,
        RETAINED_DONORS_FIELD: firestore.DELETE_FIELD,
        MERGE_TARGET_FIELD: firestore.DELETE_FIELD,
        MERGE_PLAN_FIELD: firestore.DELETE_FIELD,
    }
    for field in AUDIO_PURGE_CUSTODY_FIELDS:
        if field not in row:
            del clear[field]
    return clear


@dataclass(frozen=True)
class AudioPurgeClaim:
    """What the purge owes before deleting blobs. ``intakes``: none, inline, pending or done."""

    custody_invalidated: bool = False
    intakes: str = 'none'
    donor_ids: tuple[str, ...] = ()
    go_source_ids: tuple[str, ...] = ()
    blocked: tuple[str, ...] = ()


def audio_purge_due(row):
    return bool(
        row.get('recording')
        and row.get('v3_audio_purge_pending')
        and not row.get('v3_backfill_run')
        and not row.get('claims')
        and not row.get('v3_pending')
        and row.get('status') == 'completed'
    )


def _merged_ids(row, *excluded):
    ids = dict.fromkeys(row.get('sync_merged_from') or [])
    return [cid for cid in ids if isinstance(cid, str) and cid and '/' not in cid and cid not in excluded]


def _go_sources(rid, row, read):
    """``({id: row}, {id: row})``: the recording and merged rows Go Batch must close, and the proven audio sources.

    Where Go runs, the recording and every merged row that ends at it are closed: Go can hold audio that only its own
    ledger ties to them. A bound row whose redirects break off is closed too. A listed row that is live, or now leads
    to another live conversation, is not this recording's. Only one that leads all the way to it is proven.

    A session's audio is saved under the conversation that was live at the time. So a recording Go never published to
    holds some too if a Go recording had merged into it, and its own ``sync_merged_from`` still names that one. Any
    other's is left alone. One an earlier claim listed is only checked for where it leads.
    """
    binding = go_conversation_purge.GO_SESSION_BINDING
    listed = row.get(AUDIO_PURGE_GO_SOURCES_FIELD) or []
    go_runs = bool(go_conversation_purge.workerd_url())
    rows = {rid: row} if row.get(binding) or go_runs else {}
    proven = {}
    for source in _merged_ids(row, rid):
        merged = read(source)
        if not merged.get('sync_merged_into'):
            continue
        published = bool(merged.get(binding))
        saved = published or source in listed or any(read(cid).get(binding) for cid in _merged_ids(merged, rid))
        end = go_conversation_purge.merge_end(source, merged, read, stop=rid)
        if published and end is None or (published or go_runs) and end == rid:
            rows[source] = merged
        if saved and end == rid:
            proven[source] = merged
    return rows, proven


def _go_audio_sources(rid, row, proven, donors, read):
    """The proven sources whose saved audio nothing but this recording can still play."""
    sources = [
        source
        for source, merged in proven.items()
        if source not in donors
        and not merged.get('claims')
        and not merged.get('v3_backfill_run')
        and merged.get(MERGE_TARGET_FIELD) in (None, rid)
    ]
    # Saved sources can lose a row after the claim. Follow deletion marks at every missing hop
    # before treating a broken chain as unowned.
    saved = [
        s
        for s in row.get(AUDIO_PURGE_GO_SOURCES_FIELD) or []
        if s not in sources and go_conversation_purge.merge_end(s, read(s), read, stop=rid) in (None, rid)
    ]
    return sources, saved


def go_purge_sources(uid, rid, *, firestore_client=None):
    """The IDs Go Batch must finish and close before ``claim_audio_purge`` may erase the recording."""
    client = firestore_client or get_firestore_client()
    conversations_ref = user_conversations(client, uid)

    @functools.cache
    def read(cid):
        return conversations_ref.document(cid).get().to_dict() or {}

    row = read(rid)
    return frozenset(_go_sources(rid, row, read)[0]) if audio_purge_due(row) else frozenset()


def claim_audio_purge(
    uid, rid, *, defer_intake_purge=False, go_closed=frozenset(), firestore_client=None, verify=None, controlled=None
):
    """Close the owner before prefix deletion so late sync cannot reuse it.

    A user deletion outranks record-WAL duplicate custody: the same commit that
    closes the owner clears the custody fields and records that the batch
    intakes are owed erasure (arming the obligations when ``defer_intake_purge``).
    A merge target's retained donors are erased with it, so the commit also
    writes each donor's deletion intent and clears its custody; an erased donor
    is removed from its live successor's lineage. ``go_closed`` holds the
    ``go_purge_sources`` Go Batch has closed; one it has not raises, because Go
    may still hold speech no card shows. The Go audio saved under a source that
    provably ends here is erased too, and the commit marks that source and each
    donor as erased. The first commit lists every such source on the recording;
    later commits recheck just the next batch and its redirects. The final
    check under the gate covers the complete list before any blob deletion. Where purges are dispatched
    (``defer_intake_purge``), the last commit also owes the later erasures of
    everything the caller is about to erase, in one row that also takes over
    those of the recording's deleted cards. Returns False when the row is not
    purgeable, else an ``AudioPurgeClaim``.
    """
    client = firestore_client or get_firestore_client()
    conversations_ref = user_conversations(client, uid)
    ref = conversations_ref.document(rid)
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    remaining = None
    initial_ids = []

    @firestore.transactional
    def claim(tx):
        mark_ref = tombstones.document(rid)
        pair = {snap.reference.path: snap for snap in client.get_all([ref, mark_ref], transaction=tx)}
        root, intent = pair[ref.path], pair[mark_ref.path]
        row = root.to_dict() or {}
        if controlled is not None:
            controlled(tx)
        if not audio_purge_due(row):
            if row.get('v3_audio_purge_pending'):
                tx.update(ref, {'v3_audio_purge_retry_after': datetime.now(timezone.utc) + timedelta(days=1)})
            return False, []

        @functools.cache
        def snapshot_of(cid):
            return conversations_ref.document(cid).get(transaction=tx)

        def read(cid):
            return snapshot_of(cid).to_dict() or {}

        @functools.cache
        def redirect(cid):
            current = snapshot_of(cid)
            if current.exists:
                return {'deleted': False, **read(cid)}
            return go_conversation_purge.moved_by_its_mark(tombstones.document(cid).get(transaction=tx))

        # Continue only the frozen work list. A changed root needs a fresh preflight.
        if remaining is not None:
            if _merged_ids(row, rid) != initial_ids:
                raise Conflict('go_sources_changed')
            batch_ids = remaining[:AUDIO_PURGE_SOURCE_BATCH]
            go_sources, proven = _go_sources(rid, {**row, 'sync_merged_from': batch_ids}, read)
            if rid not in batch_ids:
                go_sources.pop(rid, None)
        else:
            go_sources, proven = _go_sources(rid, row, read)
        if not go_sources.keys() <= go_closed:
            raise Conflict('go_speech_unfinished')
        custody = has_retained_custody(row) or has_device_original(row) or bool(row.get(MERGE_PLAN_FIELD))
        owed = row.get(AUDIO_PURGE_INTAKES_FIELD)
        if custody and owed is None:
            owed = 'inline'
        donors = list(row.get(AUDIO_PURGE_DONORS_FIELD) or [])
        retained = row.get(RETAINED_DONORS_FIELD) if custody else None
        if isinstance(retained, list) and retained and not donors:
            # The donor list goes with custody; the erase it is owed may run sweeps later.
            donors = [d for d in retained if isinstance(d, str) and d and '/' not in d and d != rid]
        # Every read precedes the first write, including the reverse listing proof.
        donor_rows = {donor: snapshot_of(donor) for donor in donors}
        donor_intents = {donor: tombstones.document(donor).get(transaction=tx) for donor in donors}
        # A donor another target now retains is not this recording's to erase.
        donors = [
            donor
            for donor in donors
            if not isinstance(target := (donor_rows[donor].to_dict() or {}).get(MERGE_TARGET_FIELD), str)
            or target == rid
        ]
        owners = (rid, *donors)
        marks = {rid: intent, **donor_intents}
        snapshots = {rid: root, **donor_rows}
        now = datetime.now(timezone.utc)

        def blocked(cid, current, mark, *, listings):
            data, evidence = current.to_dict() or {}, mark.to_dict() or {}
            return (
                data.get('claims')
                or data.get('v3_pending')
                or data.get('v3_backfill_run')
                or cid in owners
                and data.get('sync_merged_into') not in (None, rid)
                or evidence.get('sync_merged_into') not in (None, rid)
                or evidence.get(conversation_tombstones.ERASED_WITH) not in (None, rid)
                or audio_purge.recording_needed(
                    client, uid, cid, evidence, tx=tx, current=current, besides=rid, check_listings=listings
                )
            )

        def defer():
            if controlled is not None:
                raise Conflict('controlled_proof_changed')
            tx.update(ref, {'v3_audio_purge_retry_after': now + timedelta(days=1)})
            return False, None

        # A recording's claims are authoritative. A card can still list it after releasing its last interval.
        try:
            if blocked(rid, root, intent, listings=False) or merged_sources.recording_in_merge(client, uid, rid, tx):
                return defer()
        except conversation_tombstones.SourcesUndecided:
            return defer()
        waiting = []
        for donor in donors.copy():
            try:
                if not blocked(donor, donor_rows[donor], donor_intents[donor], listings=True):
                    continue
            except conversation_tombstones.SourcesUndecided:
                pass
            donors.remove(donor)
            waiting.append(donor)
        owners = (rid, *donors)
        if remaining is None:
            go_audio, unowned = _go_audio_sources(rid, row, proven, [*donors, *waiting], redirect)
        else:
            go_audio = list(row.get(AUDIO_PURGE_GO_SOURCES_FIELD) or [])
            unowned = []
        unsettled = remaining if remaining is not None else list(dict.fromkeys([*go_sources, *go_audio]))
        batch = unsettled[:AUDIO_PURGE_SOURCE_BATCH]
        # A source must be free both when we mark it and when we use the mark. Check only this
        # write batch during the claim. The last read under the audio gate covers all the blobs.
        if verify is not None:
            if custody or not intent.exists or any(not donor_intents[d].exists for d in donors):
                return defer()
            candidates = go_audio + unowned
        else:
            candidates = [cid for cid in batch if cid not in owners and cid not in waiting]
        blocked_go = set()
        # Each alternative in the merge guard expands to four filters. Leave space for document order.
        group_size = 24
        former = frozenset(_merged_ids(row, rid))
        for i in range(0, len(candidates), group_size):
            group = candidates[i : i + group_size]
            try:
                listed = merged_sources.listed_by_a_living(client, uid, group, rid, tx)
            except conversation_tombstones.SourcesUndecided:
                listed = True
            evidence = {m.id: m for m in client.get_all([tombstones.document(cid) for cid in group], transaction=tx)}
            for cid in group:
                try:
                    if (
                        (
                            listed
                            and merged_sources.listed_by_a_living(
                                client,
                                uid,
                                cid,
                                rid,
                                tx,
                                former=former if cid in proven and read(cid).get('sync_merged_into') == rid else (),
                            )
                        )
                        or read(cid).get(MERGE_TARGET_FIELD) not in (None, rid)
                        or blocked(cid, snapshot_of(cid), evidence[cid], listings=False)
                        or cid in go_audio
                        and (cid not in proven or verify is not None and not read(cid).get('v3_audio_erased'))
                    ):
                        blocked_go.add(cid)
                except conversation_tombstones.SourcesUndecided:
                    blocked_go.add(cid)
        if verify is not None:
            # Newly eligible sources need their own claim. Do not delay the independent ones.
            blocked_go.update(set(candidates) - set(verify.go_source_ids))
            waiting.extend(set(donors) - set(verify.donor_ids))
            return (
                replace(
                    verify,
                    donor_ids=tuple(cid for cid in donors if cid not in waiting),
                    go_source_ids=tuple(cid for cid in candidates if cid not in blocked_go),
                    blocked=tuple(waiting) + tuple(sorted(blocked_go)),
                ),
                [],
            )
        armed = {owner: job_ref(client, uid, owner).get(transaction=tx).exists for owner in owners} if owed else {}
        successor_id = row.get(MERGE_TARGET_FIELD) if custody else None
        successor_ref = (
            conversations_ref.document(successor_id) if isinstance(successor_id, str) and successor_id else None
        )
        successor = (successor_ref.get(transaction=tx).to_dict() or {}) if successor_ref is not None else {}
        later, cards = [], []
        if defer_intake_purge:
            later = session_audio_purge_jobs.covered_by_delete(tx, client, uid, rid)
            if not later:
                deleted_cards = [span.get('conversation_id') for span in row.get('deleted_spans') or []]
                cards = session_audio_purge_jobs.replaceable_cards(tx, client, uid, deleted_cards, rid)
        if controlled is not None and (
            defer_intake_purge or owed or donors or waiting or set(unsettled) - {rid} or go_audio or unowned
        ):
            raise Conflict('controlled_scope_changed')
        # A donor goes with the recording, so its record says the same.
        scope = (intent.to_dict() or {}).get(DELETE_SCOPE) if intent.exists else NOT_BY_PERSON
        for owner in owners:
            snapshot = snapshots[owner]
            data = snapshot.to_dict() or {}
            if not marks[owner].exists:
                tx.set(
                    tombstones.document(owner),
                    {
                        **deletion_metadata(owner, data, now),
                        **scope_fields(scope if owner == rid or owner in donors else NOT_BY_PERSON),
                        'recording_purge': True,
                        'recording_claimants': conversation_tombstones.recording_claimants(data),
                    },
                )
        for donor in donors:
            snapshot = donor_rows[donor]
            donor_row = (snapshot.to_dict() or {}) if snapshot.exists else {}
            stale = _custody_clear(donor_row)
            if snapshot.exists and (stale or not (donor_row.get('deleted') and donor_row.get('v3_audio_erased'))):
                tx.update(conversations_ref.document(donor), {**stale, 'deleted': True, 'v3_audio_erased': True})
        lineage = {}
        retained_lineage = successor.get(RETAINED_DONORS_FIELD) or []
        if rid in retained_lineage:
            lineage[RETAINED_DONORS_FIELD] = [value for value in retained_lineage if value != rid]
        merged_lineage = successor.get('sync_merged_from') or []
        if rid in merged_lineage:
            lineage['sync_merged_from'] = [value for value in merged_lineage if value != rid]
        if lineage:
            # The erased donor leaves its successor's lineage, so no later delete or merge resolves it.
            tx.update(successor_ref, lineage)
        for source in batch:
            if source in waiting or source in blocked_go:
                continue
            if source in go_sources and controlled is None:
                # Go Batch keeps its own copy of the words it published to each of these.
                go_conversation_purge.arm(tx, client, uid, source, go_sources[source], owner_deleted=True)
            if source in go_audio and not proven[source].get('v3_audio_erased'):
                tx.update(conversations_ref.document(source), {'v3_audio_erased': True})
        go_audio += unowned
        updates: dict[str, Any] = {'deleted': True, 'v3_audio_erased': True}
        if custody:
            updates.update(_custody_clear(row))
        if donors + waiting != list(row.get(AUDIO_PURGE_DONORS_FIELD) or []):
            updates[AUDIO_PURGE_DONORS_FIELD] = donors + waiting
        if go_audio != list(row.get(AUDIO_PURGE_GO_SOURCES_FIELD) or []):
            updates[AUDIO_PURGE_GO_SOURCES_FIELD] = go_audio
        if defer_intake_purge and (owed == 'inline' or owed == 'armed' and any(not marks[d].exists for d in donors)):
            for owner in owners:
                if not armed[owner] and (owed == 'inline' or not marks[owner].exists):
                    # Each owner's tombstone above is the obligation runner's deletion intent.
                    tx.set(job_ref(client, uid, owner), arm_fields(uid, owner))
                    armed[owner] = True
            owed = 'armed'
        if owed and owed != row.get(AUDIO_PURGE_INTAKES_FIELD):
            updates[AUDIO_PURGE_INTAKES_FIELD] = owed
        tx.update(ref, updates)
        more = len(batch) < len(unsettled)
        if defer_intake_purge and not more:
            session_audio_purge_jobs.schedule(tx, client, uid, [*go_audio, *donors], rid, later, cards)
        pending = any(armed.values())
        if owed == 'armed':
            # Without dispatch the sweep erases inline; absent armed obligations were run to completion.
            intakes = ('pending' if defer_intake_purge else 'inline') if pending else 'done'
        else:
            intakes = owed or 'none'
        purge = AudioPurgeClaim(
            custody_invalidated=custody, intakes=intakes, donor_ids=tuple(donors), go_source_ids=tuple(go_audio)
        )
        return purge, (unsettled[len(batch) :], _merged_ids(row, rid)) if more else []

    purge, more = claim(client.transaction())
    custody_invalidated = purge and purge.custody_invalidated
    while purge and more:
        remaining, initial_ids = more
        purge, more = claim(client.transaction())
    if more is None:
        # Count a committed deferral once, even if Firestore retried the transaction.
        metrics.AUDIO_PURGES.labels('blocked').inc()
    if verify is not None:
        return purge
    # The first commit clears the custody, so a later one no longer sees it.
    return replace(purge, custody_invalidated=custody_invalidated) if purge else False


def transfer_claims(uid, sources, target, *, resumed=False, firestore_client=None):
    """Replace source claims with the durable merged window before source erase.

    A card lists recordings it no longer holds, and they can be erased. A resumed merge passes
    over those: its result is already final, and a refusal would keep its sources for good.

    Return only the recording IDs appended by this transaction.
    Sync can move a card's speech to another recording after the caller read the card, so the
    recordings of the stored row count too. The merged card then lists them, for its own delete.
    """
    client = firestore_client or get_firestore_client()
    coll = user_conversations(client, uid)
    listed = {rid for row in sources for rid in row.get('v3_recording_ids') or []}
    source_ids = {r['id'] for r in sources}

    @firestore.transactional
    def transfer(tx):
        target_ref = coll.document(target['id'])
        target_row = target_ref.get(transaction=tx).to_dict() or {}
        markers = client.collection('users').document(uid).collection('deleted_conversations')
        target_mark = markers.document(target['id'])
        target_deleted = target_row.get('deleted') or target_mark.get(transaction=tx).exists
        source_rows = [(r['id'], coll.document(r['id']).get(transaction=tx)) for r in sources]
        stored = {rid for _, snap in source_rows for rid in (snap.to_dict() or {}).get('v3_recording_ids') or []}
        records = [(rid, coll.document(rid).get(transaction=tx)) for rid in sorted(listed | stored)]
        if not target_row or target_deleted:
            raise Conflict('merge_target_unavailable')
        if any(holds_original(snap.to_dict()) for _, snap in source_rows):
            raise Conflict('merge_original_unavailable')
        # A durable manual merge must never lift a late deletion block, including on replay.
        if target_row.get(TARGET_JOB):
            if any(unsafe_speech(snap.to_dict() or {}, transferred_to=target['id']) for _, snap in source_rows):
                raise Conflict('merge_source_unavailable')
            for rid, snapshot in records:
                row = snapshot.to_dict() or {}
                if (
                    row.get('recording') is not True
                    or any(
                        row.get(k)
                        for k in (
                            'deleted',
                            'is_deleted',
                            'is_locked',
                            'v3_pending',
                            'v3_audio_erased',
                            'v3_audio_purge_pending',
                            'v3_text_erased',
                            'v3_recording_text_erased',
                            policy.OWNER_DELETED,
                        )
                    )
                    or recording_cuts.shows_deletion(row)
                    or markers.document(rid).get(transaction=tx).exists
                ):
                    raise Conflict('merge_recording_unavailable')
        held = set()
        for rid, snapshot in records:
            row = snapshot.to_dict() or {}
            if resumed and (not snapshot.exists or row.get('deleted')):
                continue
            if row.get('deleted'):
                raise Conflict('merge_recording_unavailable')
            if any(c['conversation_id'] in {*source_ids, target['id']} for c in row.get('claims') or []):
                held.add(rid)
            claims = [c for c in row.get('claims') or [] if c['conversation_id'] not in source_ids]
            claims.extend(
                {**claim, 'conversation_id': target['id']}
                for claim in row.get('claims') or []
                if claim['conversation_id'] in source_ids
            )
            # The merged card is live and holds these intervals now, even if a source was deleted meanwhile.
            unblocked = recording_cuts.lift_blocks(row, source_ids)
            tx.update(coll.document(rid), {'claims': unique_claims(claims), **unblocked})
        named = target_row.get('v3_recording_ids') or []
        unlisted = sorted(held - set(named))
        if held and (unlisted or target_row.get('has_sync_speech') is not True):
            tx.update(target_ref, {'v3_recording_ids': [*named, *unlisted], **sync_hint(target_row, has_sync=True)})
        for cid, snapshot in source_rows:
            if snapshot.exists:
                tx.update(coll.document(cid), {'v3_claims_transferred_to': target['id']})

        return unlisted

    return transfer(client.transaction())


def outline_attempt(
    uid,
    token,
    fingerprint,
    source_ids=(),
    *,
    key='builder',
    preemptible=False,
    firestore_client=None,
    expected_ranges=None,
):
    if preemptible and key != 'builder':
        raise ValueError('only the live builder outline can be promoted on open')
    client = firestore_client or get_firestore_client()
    ref = leases.lease_ref(client, uid, key)

    @firestore.transactional
    def begin(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        if row.get('token') != token or row.get('until', datetime.min.replace(tzinfo=timezone.utc)) <= datetime.now(
            timezone.utc
        ):
            raise Conflict('lease_lost')
        field = 'outline_flex_attempts' if preemptible else 'outline_attempts'
        attempts = dict(row.get(field) or {})
        count = attempts.get(fingerprint, 0)
        if count >= (1 if preemptible else 2):
            return False
        if source_ids:
            coll = user_conversations(client, uid)
            refs = [coll.document(rid) for rid in source_ids]
            # The same transaction that charges the call must still see the selected speech.
            fields = [
                'processing_tier',
                'deleted',
                'is_deleted',
                'v3_text_erased',
                'pre_pairing_quarantined',
                'home_hidden_reason',
                'is_locked',
                'v3_audio_erased',
                'v3_audio_purge_pending',
                'v3_recording_text_erased',
                policy.OWNER_DELETED,
                'deleted_spans',
                'send_blocked_spans',
            ]
            sources = {s.id: s.to_dict() for s in client.get_all(refs, field_paths=fields, transaction=tx) if s.exists}
            if set(sources) != set(source_ids):
                raise Conflict('source_changed')
            for rid, source in sources.items():
                current = (source.get('deleted_spans', []), source.get('send_blocked_spans', []))
                if (
                    source.get('processing_tier') == 'historical'
                    or policy.outline_withheld(source)
                    or current != (expected_ranges or {}).get(rid, ([], []))
                ):
                    raise Conflict('source_changed')
            markers = client.collection('users').document(uid).collection('deleted_conversations')
            checked = {
                s.id
                for s in client.get_all([markers.document(rid) for rid in sources], field_paths=['id'], transaction=tx)
                if not s.exists
            }
            if checked != set(sources):
                raise Conflict('source_changed')
        attempts[fingerprint] = count + 1
        update: dict[str, Any] = {field: dict(list(attempts.items())[-128:])}
        if preemptible:
            update['llm_preemptible'] = True
        tx.update(ref, update)
        return True

    return run_preloaded_transaction_with_contention_retry(client, begin)


def update_early_name(
    uid, cid, wake, *, attempt=None, result=None, refund=False, retry=False, rewrites=True, firestore_client=None
):
    """Only the waiting task may claim. Only its exact input may publish or refund."""
    client = firestore_client or get_firestore_client()
    coll = user_conversations(client, uid)
    ref = coll.document(cid)
    deletion_ref = account_deletion_document(uid, firestore_client=client)

    @firestore.transactional
    def write(tx):
        snapshot = ref.get(transaction=tx)
        row = snapshot.to_dict() or {}
        state = dict(row.get(policy.EARLY_NAME) or {})
        revision = row.get('sync_content_revision')
        if not (
            live_title_enabled()
            and revision
            and isinstance(row.get('finished_at'), datetime)
            and policy.live_title_candidate(row)
            and state.get('covered') != revision
        ):
            return {}
        if attempt is None:
            if state.get('wake') != wake:
                # A prior delivery may have moved the wake but failed to enqueue its successor.
                return {'wake': state['wake']} if retry and state.get('wake') else {}
            if (state.get('attempt') or [None])[0] == revision:
                return {}
        elif state.get('attempt') != attempt or revision != attempt[0]:
            return {}
        deletion = deletion_ref.get(transaction=tx)
        if account_deletion_marker_blocks_access(
            marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
        ):
            return {}
        now = datetime.now(timezone.utc)
        due = policy.quiet_deadline(row)
        if due > now.timestamp():
            if attempt is not None:
                return {}
            state['wake'] = [revision, due]
            tx.update(ref, {policy.EARLY_NAME: state})
            return {'wake': state['wake']}

        # Both writers mark their recording pending before its words reach the derived card.
        sources = state.get('sources') or []
        for i, rid in enumerate(row.get('v3_recording_ids') or ()):
            source = coll.document(rid).get(transaction=tx, field_paths=policy.NAME_SOURCE_FIELDS).to_dict() or {}
            if (
                not source
                or not policy.name_allowed(source)
                or source.get('v3_manual_end')
                or source.get('v3_manual_end_requested')
            ):
                return {}
            planned = sources[i] if i < len(sources) else None
            moved = sync_landing_changed(planned, source) if planned else source.get('v3_pending')
            if moved:
                if attempt is None:
                    # These words are owed a builder pass. It plans the next wake, always under a new task name.
                    state['after'] = state.pop('wake')[1]
                    tx.update(ref, {policy.EARLY_NAME: state})
                return {}

        if attempt is None:
            decoded = decode_row(uid, snapshot)
            from utils.conversations import generation_disclosure

            if not generation_disclosure.whole(uid, decoded, checked=False, client=client):
                return {}
            transcript, words = policy.name_input((decoded or {}).get('transcript_segments') or [])
            if words < policy.MIN_TASK_WORDS:
                return {}
            state.pop('wake')
            if not policy.name_due(words, state.get('words', 0), rewrites):
                # Count from the last saved name, even across several additions.
                state['covered'] = revision
                tx.update(ref, {policy.EARLY_NAME: state})
                return {'held': policy.name_due(words, state.get('words', 0))}
            state['attempt'] = [revision, words]
            state.setdefault('first_due', due)
            tx.update(ref, {policy.EARLY_NAME: state})
            return {'attempt': state['attempt'], 'transcript': transcript}
        if refund:
            state.pop('attempt')
            state['wake'] = wake
            tx.update(ref, {policy.EARLY_NAME: state})
            return {}
        if not result:
            return {}
        title, gist = result
        state.update(covered=revision, words=attempt[1], ciphertext=encrypt(gist, uid))
        first = 'first_at' not in state
        state.setdefault('first_at', now)
        row['structured'] = {**(row.get('structured') or {}), 'title': title}
        tx.update(
            ref,
            {
                'structured': row['structured'],
                policy.LIVE_TITLE_STATE: 'published',
                policy.EARLY_NAME: state,
                **stamp_home_display(uid, row, 'conversation'),
            },
        )
        return {'delay': now.timestamp() - due, 'first': first}

    return run_preloaded_transaction_with_contention_retry(client, write)
