"""End checkpoint receipts: ids, keys, the batch-lane completion write and the late-tail marks.

Kept free of conversation and sync imports so the batch pipeline worker image, which ships only
part of the backend, can publish a receipt (utils.conversations.end_checkpoint re-exports these).
"""

import json
import logging
from collections import Counter
from datetime import datetime
from uuid import UUID

from config.end_checkpoint import enabled

logger = logging.getLogger(__name__)
TTL = 600


def identifier(value):
    if not isinstance(value, str) or len(value) != 36 or not enabled():
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    return str(parsed) if parsed.version == 4 else None


def key(uid, end_id):
    return f'end_checkpoint:{uid}:{end_id}'


def receipt(status, conversation_id, through_s, segments):
    return dict(status=status, conversation_id=conversation_id, through_s=through_s, segments=segments)


def batch_completed(job, result, segments):
    from database.redis_db import request_deadline_redis_client
    from database.sync_ledger import is_valid_completed_sync_content_result

    end_id = identifier(job.get('end_id'))
    if not end_id or not is_valid_completed_sync_content_result(result):
        return
    owners = set(result.get('new_memories') or []) | set(result.get('updated_memories') or [])
    target = job.get('target_conversation_id')
    if result.get('reason_code') == 'source_deleted' or result.get('no_recoverable_speech_segments'):
        return
    speech = segments and result.get('outcome') != 'expected_silence'
    if len(owners) > 1 or (target and owners and owners != {target}) or (speech and not owners):
        return
    target = target or next(iter(owners), None)
    value = receipt('drained', target, job.get('end_through_s'), segments)
    try:
        request_deadline_redis_client().set(key(job['uid'], end_id), json.dumps(value), ex=TTL)
    except Exception as error:
        logger.warning('event=end_checkpoint_store outcome=unavailable exception_type=%s', type(error).__name__)


def _words(text):
    return [word for word in (w.strip('.,!?;:"\'()').lower() for w in (text or '').split()) if word]


def late_tail_patch(row, starts, revision, *, texts=None, existing_texts=None):
    """Mark a rewrite when speech from before the End lands after it was finalized.

    With [texts] (one per start) and [existing_texts], only words the row did not already hold count:
    a safety-copy re-transcription of speech the live socket already delivered is not a late tail.
    """
    cut = row.get('end_checkpoint_at')
    if not (isinstance(cut, datetime) and row.get('status') in ('completed', 'processing') and enabled()):
        return {}
    cut_s = cut.timestamp()
    if texts is None:
        early = any(start < cut_s for start in starts)
    else:
        incoming = Counter(word for start, text in zip(starts, texts) if start < cut_s for word in _words(text))
        held = Counter(word for text in existing_texts or () for word in _words(text))
        early = bool(incoming - held)
    if early:
        return {'end_tail_revision': revision, 'end_tail_pending': False}
    return {}


def owes_tail(row):
    return bool(
        row.get('end_tail_revision') and row['end_tail_revision'] == row.get('sync_content_revision') and enabled()
    )
