"""Defer a first automatic summary and its downstream memory work until a GUI open, keeping the transcript readable.

A deferred row has no deadline. It carries ``v3_unopened`` instead of ``v3_process_pending``, so no pending scan,
sweep or retry reads or wakes it; only an explicit GUI open (``promote``) owes its summary again.
"""

import logging
from datetime import datetime, timedelta

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database import agent_reader, conversations_v3 as store, redis_db
from models.finalization_owner import python_owns_finalization
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.v3 import triggers
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
# Admit only a fresh close, never an old row a later pass replans (a row already deferred stays deferred).
FRESH = timedelta(hours=2)
CREDENTIALS = (('mcp_api_keys', 'user_id'), ('mcp_oauth_grants', 'uid'), ('dev_api_keys', 'user_id'))
# Only the iOS and Android apps are trusted to mark every user open with X-Omi-Recording-Detail (SCA-3655 F1).
MARKS_OPENS = frozenset({'ios', 'android'})


def opened_by(request) -> bool:
    """Whether a detail read is a GUI open. Without the header, any client but iOS/Android opens, so none strands a row."""
    if request is None:
        return False
    intent = request.headers.get('X-Omi-Recording-Detail')
    if intent is not None:
        return intent == '1'
    return (request.headers.get('X-App-Platform') or '').strip().lower() not in MARKS_OPENS


def eligible(row):
    return (
        row.get('v3_derived')
        and python_owns_finalization(row)
        and not is_pre_pairing_quarantined(row)
        and not any(
            row.get(k)
            for k in (
                'deleted',
                'discarded',
                'is_locked',
                'manual_end',
                'backfilled',
                'home_hidden',
                'v3_process_failed',
                'v3_notes_written',
                'v3_process_attempts',
            )
        )
    )


def has_agent_credentials(uid):
    # Exclude even revoked credentials. Never fetch secrets or infer absence from an error.
    client = store.get_firestore_client()
    for collection, field in CREDENTIALS:
        query = client.collection(collection).where(filter=FieldFilter(field, '==', uid)).select([]).limit(1)
        if list(query.stream()):
            return True
    return False


def stored_outline(group, ownership):
    """Keep the published outline when late speech falls entirely inside one deferred card."""
    if ownership is None or not group.get('lines'):
        return None
    lines = group['lines']
    owner = ownership.owner_of(lines[0])
    if not owner or not owner.get('v3_unopened') or not eligible(owner):
        return None
    if any(ownership.owner_of(line) is not owner for line in lines[1:]):
        return None
    structured = owner.get('structured') or {}
    return {
        '_deferred_outline_owner': owner['id'],
        'first_line': 1,
        'title': structured.get('title') or '',
        'line': structured.get('overview') or '',
        'kind': owner.get('outline_kind') or owner.get('kind') or 'conversation',
        'emoji': structured.get('emoji') or '💬',
        'people': [],
        'sections': [],
    }


def mark(uid, rows, existing, now):
    candidates = [
        row
        for row in rows
        if eligible(row)
        and row.get('v3_process_pending')
        and row.get('status') == 'processing'
        and row.get('transcript_segments')
        and not row.get('v3_process_retry_after')
        and not (prior := existing.get(row['id'], {})).get('v3_process_pending')
        and (prior.get('v3_unopened') or not row.get('v3_rewrites'))
        and isinstance(row.get('finished_at'), datetime)
        and row['finished_at'] <= now
        and (prior.get('v3_unopened') or now - FRESH < row['finished_at'])
    ]
    if not candidates:
        return
    try:
        redis = redis_db.request_deadline_redis_client()
        if agent_reader.cached(redis, uid):
            return
        if has_agent_credentials(uid):
            agent_reader.note(uid)
            return
        seen = redis.mget([f"v3:first_open:{uid}:{row['id']}" for row in candidates])
        waiting = [row for row, value in zip(candidates, seen, strict=True) if value is None]
    except Exception as error:
        logger.warning('event=v3_unopened outcome=eager exception_type=%s', type(error).__name__)
        record_fallback(
            component='conversations_v3', from_mode='unopened', to_mode='eager', reason='other', outcome='recovered'
        )
        return
    for row in waiting:
        # This is a complete transcript. Never use processing_deferred (a consent hold). Clearing the pending
        # marker takes the row out of every pending scan and sweep: nothing but a GUI open drains it.
        defer(row)


def defer(row):
    row.update(status='completed', tile_state='done', v3_unopened=True, v3_process_pending=False)


def promote(uid, row) -> bool:
    """Only an explicit GUI open may release a deferred row. Keep unrelated retry fences intact."""
    if not row.get('v3_unopened'):
        return True
    try:
        client = store.get_firestore_client()
        ref = store.user_conversations(client, uid).document(row['id'])

        @firestore.transactional
        def release(tx):
            current = ref.get(transaction=tx).to_dict() or {}
            # Detail and stream can race. Only the first releases and queues the latest revision.
            if not current.get('v3_unopened'):
                return bool(current.get('v3_process_pending') or current.get('v3_notes_written')), None
            if current.get('v3_process_pending') or not eligible(current):
                return False, None
            patch = {'v3_unopened': False, 'v3_process_pending': True, 'tile_state': 'writing'}
            tx.update(ref, patch)
            return True, {**current, **patch}

        released, ready = release(client.transaction())
    except Exception as error:
        logger.warning('event=v3_unopened outcome=promotion_error exception_type=%s', type(error).__name__)
        return False
    if ready:
        try:
            # The pending marker also feeds the independent sweep if this dispatch fails.
            triggers.enqueue_summary(uid, ready, source='summary_open', user_ended=True)
        except Exception as error:
            logger.warning('event=v3_unopened outcome=dispatch_error exception_type=%s', type(error).__name__)
    return released
