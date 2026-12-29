"""Offer a late recording upload to parts custody, and its uncovered speech to Go."""

import hashlib
import logging
import math

from fastapi.responses import JSONResponse

from config.refactor_modes import default_on
from utils.batch_pipeline import recording_parts as parts
from utils.batch_pipeline.audio import audio_unit
from utils.executors import db_executor, run_blocking, storage_executor, sync_executor
from utils.sync.record_token_lease import handoff_committed

logger = logging.getLogger(__name__)


class Refused(Exception):
    """This upload keeps the refusal it gets today. The argument is the cause."""


async def accept(store, uid, cid, sid, source, device, clock, content_id, paths, pin, admit):
    """A refusal stays a refusal on any missed fence or readback."""
    try:
        receipt, transcribe, manifest, payloads = await run_blocking(
            storage_executor, parts.take, store, uid, cid, sid, source, device, clock, content_id, paths
        )
    except Exception as error:
        logger.info('event=recording_parts_refused error_type=%s', type(error).__name__)
        return None
    if transcribe and default_on('SYNC_PART_TRANSCRIBE') and admit and pin and pin.admits_go:
        try:
            cuts = await run_blocking(sync_executor, parts.speech_cuts, store, uid, manifest, payloads, source, device)
            cost = sum(math.ceil(len(pcm) / 32000) for _, pcm in cuts)
            if cuts and await run_blocking(db_executor, parts.reserve, store.client, uid, receipt['job_id'], cost):

                def decode(maximum):
                    if not parts.status(uid, receipt['job_id']):
                        raise Refused('deleted')
                    for at, pcm in cuts:
                        unit = audio_unit(at, pcm)
                        if unit.duration_seconds > maximum:
                            raise Refused('too_large')
                        yield unit

                job_id = receipt['job_id']
                if not isinstance(job_id, str):
                    raise Refused('invalid_job_id')
                await admit(
                    content_id=hashlib.sha256(job_id.encode()).hexdigest(),
                    decode=decode,
                    routing_pin=pin,
                    v3_required=True,
                )
        except Exception as error:
            logger.warning('event=recording_parts_transcription_failed error_type=%s', type(error).__name__)
        try:
            if await run_blocking(storage_executor, parts.status, uid, receipt['job_id']) != receipt:
                return None
        except Exception:
            return None
    handoff_committed()
    return JSONResponse(status_code=202, content=receipt)
