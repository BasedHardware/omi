"""Prepare one incomplete recording from a new authenticated retry. Never a receipt."""

import logging
import time
from functools import partial as bind

from config import batch_pipeline_retry_partial as trial
from config import record_partial, record_seal_rules
from config.batch_pipeline_record_wal_handoff import handoff_enabled
from config.record_audio import record_identity
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor

logger = logging.getLogger(__name__)


def _permitted(key: str) -> bool:
    return (
        trial.selected(key)
        and record_partial.enabled()
        and record_seal_rules.token_lease_mode() == 'off'
        and not handoff_enabled()
    )


async def attempt(store, uid, cid, session_id, source, device_id, content_id, paths, *, continuation):
    """Only reached after the archive hook and all expired-session admission guards.

    Checking the switch before writing and again at commit leaves the phone
    authoritative if the selected recording changes mid-request.
    """
    key, _ = record_identity(uid, cid)
    if not _permitted(key):
        return
    stage = 'validate'
    try:
        from utils.batch_pipeline import record_retry_audio as audio
        from utils.batch_pipeline.record_retry_write import create_retry_chunk

        if continuation:
            from utils.batch_pipeline import record_retry_next as partial
        else:
            from utils.batch_pipeline import record_retry_partial as partial
        interval = await run_blocking(sync_executor, audio.validate_retry_audio, uid, paths, content_id=content_id)
        if interval is None:
            return
        stage = 'reserve'
        if not _permitted(key):
            return
        candidate = await run_blocking(
            db_executor,
            partial.prepare,
            store,
            uid=uid,
            cid=cid,
            session_id=session_id,
            source=source,
            device_id=device_id,
            content_id=content_id,
            audio_start=interval[0],
            audio_end=interval[1],
        )
        if candidate is None:
            return

        def still_authorized():
            return _permitted(key) and partial.check_authority(store, candidate)

        stage = 'retain'
        budget = min(45.0, candidate.lease_expires_at.timestamp() - time.time() - 60)
        if budget <= 0 or not _permitted(key):
            return
        proof = await run_blocking(
            storage_executor,
            audio.retain_retry_audio,
            uid,
            cid,
            candidate.row,
            paths,
            content_id=content_id,
            check_authority=still_authorized,
            create_chunk=bind(create_retry_chunk, store, candidate),
            deadline=time.monotonic() + budget,
        )
        stage = 'register'
        if not _permitted(key):
            return
        committed = await run_blocking(
            db_executor,
            partial.commit,
            store,
            candidate,
            audio_start=proof.audio_start,
            audio_end=proof.audio_end,
            proof_sha256=proof.proof_sha256,
            audio_spans=proof.audio_spans,
        )
        if committed:
            logger.info('event=record_retry_partial outcome=registered')
    except Exception:
        # Never turn a transient failure into a terminal conflict or release
        # the phone copy. The original pending response is still returned.
        logger.warning('event=record_retry_partial outcome=unavailable stage=%s', stage)
