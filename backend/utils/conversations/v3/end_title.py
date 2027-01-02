"""A transient title on the authenticated native Finish response, from its accepted live words.

No transcript, derived identity or completion proof is written. Canonical batch still owns all notes.
A window response resolves only its persisted last source with the exact stored Finish-window link;
it never guesses a source by recency. The response keeps the window identity. A short encrypted Redis
cache keyed to the native source and End instant deduplicates retries and expires the preview.
"""

import hashlib
import logging
import uuid
from concurrent.futures import TimeoutError
from datetime import datetime, timezone

from utils.conversations.v3 import live_tail
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
WAIT_SECONDS = 3.0
CACHE_SECONDS = 300
PENDING = 'pending'


def _privacy(uid, cid, window_id=None):
    from database._client import get_firestore_client
    from database.batch_pipeline_privacy import assert_batch_write_allowed

    client = get_firestore_client()
    ids = (cid, window_id) if window_id else (cid,)
    assert_batch_write_allowed(client, None, uid, conversation_ids=ids, allow_token_mint=False)
    from database.conversations import get_conversation

    row = get_conversation(uid, cid, firestore_client=client) or {}
    from utils.conversations.v3.live import FINISH_WINDOW_FIELD
    from utils.conversations import generation_disclosure

    if window_id:
        # request_finish writes this exact link while holding the window and its last
        # source. A source that merely overlaps the window cannot authorize a preview.
        intent = (
            row.get('record_lane_owner') == 'batch_live_v1'
            and row.get(FINISH_WINDOW_FIELD) == window_id
            and (row.get('v3_manual_end_requested') is True or row.get('v3_manual_end') is True)
        )
    else:
        intent = bool(row.get('v3_native_manual_stop'))
    return bool(
        row.get('recording') is True
        and generation_disclosure.teachable(uid, row)
        and intent
        and row.get('status') in {'processing', 'completed'}
        and row.get('private_cloud_sync_enabled') is True
        and row.get('data_protection_level', 'enhanced') in {'standard', 'enhanced'}
        and not any(
            row.get(k)
            for k in (
                'deleted',
                'discarded',
                'is_locked',
                'uses_custom_stt',
                'sync_merged_into',
                'record_audio_partial',
                'record_upload_failed',
                'deleted_spans',
                'send_blocked_spans',
                'v3_audio_erased',
                'v3_audio_purge_pending',
            )
        )
    )


def _source(uid, cid):
    """Resolve only the response identity's exact native source, never a recent capture scan."""
    from database._client import get_firestore_client
    from database.conversations import get_conversation

    row = get_conversation(uid, cid, firestore_client=get_firestore_client()) or {}
    if row.get('recording') is True:
        return (cid, None) if _privacy(uid, cid) else None
    if (
        row.get('v3_derived') is not True
        or row.get('data_protection_level', 'enhanced') not in {'standard', 'enhanced'}
        or row.get('status') == 'failed'
        or any(row.get(k) for k in ('deleted', 'discarded', 'is_locked', 'sync_merged_into', 'uses_custom_stt'))
        or (row.get('structured') or {}).get('title')
        or (row.get('structured') or {}).get('overview')
    ):
        return None
    members = row.get('v3_recording_ids')
    if not isinstance(members, list) or not members or len(members) > 128:
        return None
    if any(not isinstance(member, str) for member in members) or len(set(members)) != len(members):
        return None
    tail = members[-1]
    if not isinstance(tail, str) or not tail or '/' in tail or tail == cid:
        return None
    return (tail, cid) if _privacy(uid, tail, cid) else None


def _generate(uid, cid, at, segments):
    from database.redis_db import r
    from utils import encryption
    from utils.conversations.v3 import models
    from utils.generated_compute import generated_compute_scope

    key = claim = None
    try:
        if not live_tail.enabled(uid):
            return ''
        source = _source(uid, cid)
        if source is None:
            return ''
        digest = hashlib.sha256(f'{uid}:{source[0]}:{at.timestamp():.3f}'.encode()).hexdigest()
        from utils.sync import stage as sync_stage

        key = sync_stage.redis_key(f'v3_end_title:{digest}')
        claim = f'{PENDING}:{uuid.uuid4().hex}'
        if not r.set(key, claim, nx=True, ex=CACHE_SECONDS):
            claim = None
            cached = r.get(key)
            if isinstance(cached, bytes):
                cached = cached.decode()
            return (
                encryption.decrypt(cached, uid)
                if cached and not cached.startswith(PENDING) and _source(uid, cid) == source
                else ''
            )
        with generated_compute_scope(uid):
            title = models.live_title(uid, segments)
        if not title or not live_tail.enabled(uid) or _source(uid, cid) != source:
            return ''
        r.set(key, encryption.encrypt(title, uid), ex=CACHE_SECONDS)
        return title
    except Exception as error:
        logger.warning('event=v3_end_title outcome=unavailable exception_type=%s', type(error).__name__)
        record_fallback(component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded')
        return ''
    finally:
        if key and claim:
            try:
                r.eval(
                    "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end",
                    1,
                    key,
                    claim,
                )
            except Exception:
                pass  # A failed attempt's claim still expires; never disturb another attempt.


def answer(uid, cut_id, baseline, raw_tail, ended_at):
    """Enrich only this response, bounded in time; failure leaves the Finish answer untouched."""
    conversation = getattr(baseline, 'conversation', None)
    if not cut_id or not raw_tail or conversation is None:
        return baseline
    try:
        status = getattr(conversation.status, 'value', conversation.status)
        if (
            status != 'processing'
            or conversation.discarded
            or conversation.uses_custom_stt
            or conversation.structured.title
            or conversation.structured.overview
        ):
            return baseline
        now = datetime.now(timezone.utc)
        from utils.conversations.v3.manual_cuts import cut_instant
        from utils.executors import llm_executor, submit_with_context

        at = cut_instant(ended_at, now)
        if ended_at is not None and at != ended_at:
            return baseline
        accepted = live_tail.accept(raw_tail, cut_at=at, uid=uid)
        lines = live_tail.uncovered(accepted or [], conversation.model_dump())
        text = live_tail.text(lines)
        if not text.strip():
            return baseline
        future = submit_with_context(llm_executor, _generate, uid, conversation.id, at, [{'text': text}])
        try:
            title = future.result(timeout=WAIT_SECONDS)
        except TimeoutError:
            future.cancel()
            logger.info('event=v3_end_title outcome=deadline')
            record_fallback(component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded')
            return baseline
        if not title:
            return baseline
        result = baseline.model_copy(deep=True)
        result.conversation.structured.title = title
        logger.info('event=v3_end_title outcome=shown')
        return result
    except Exception as error:
        logger.warning('event=v3_end_title outcome=unavailable exception_type=%s', type(error).__name__)
        record_fallback(component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded')
        return baseline
