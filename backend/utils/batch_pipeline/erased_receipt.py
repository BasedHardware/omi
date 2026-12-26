"""Answer a repeat upload whose receipt outlived its upload record (SCA-10632).

Deleting a conversation erases its jobs and the upload record, but the receipt keeps
naming the dead job. The phone polled that id, got 404, and uploaded again forever.
"""

import hashlib
import logging

from fastapi.responses import JSONResponse
from prometheus_client import Counter

from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from utils.batch_pipeline.intake_support import start_response
from utils.executors import db_executor, run_blocking
from utils.sync.admission_responses import sync_content_in_progress_response

logger = logging.getLogger(__name__)

OUTCOMES = ('erased', 'completed', 'upload_record_missing', 'no_jobs', 'read_failed', 'changed')
ORPHANED_RECEIPTS = Counter(
    'omi_batch_orphaned_receipts_total',
    'Repeat uploads whose batch receipt names an upload record that no longer exists, by what remains',
    ['outcome'],
)
for _outcome in OUTCOMES:
    ORPHANED_RECEIPTS.labels(_outcome)


def _classify(tx, uid: str, content_id: str, job_id: str) -> str:
    """What remains of the upload; raises when a purge erased part of it."""
    ledger = tx.get('content', f'{uid}/{content_id}')
    if (
        ledger.get('dispatch_protocol') != 'batch_v1'
        or ledger.get('job_id') != job_id
        or tx.get_existing('intakes', job_id) is not None
    ):
        return 'changed'
    segments = (ledger.get('batch_pipeline') or {}).get('segment_ids') or []
    owner = privacy_owner_key(uid)
    for index, segment in enumerate(segments):
        # Only a conversation purge writes this marker. A grouped upload can also name units
        # made from other files, so the unit must come from exactly these bytes.
        if segment != hashlib.sha256(f'{content_id}:{index}'.encode()).hexdigest():
            continue
        result = tx.get('results', segment)
        if result.get('projection_state') == 'erased' and result.get('owner_key') == owner:
            raise BatchPrivacyBlocked('conversation_deleted')
    if ledger.get('status') == 'completed':
        return 'completed'
    if any(tx.get_existing('jobs', segment) is not None for segment in segments):
        return 'upload_record_missing'
    return 'no_jobs'


async def batch_receipt_response(store, uid: str, content_id: str, job_id: str, status: dict | None) -> JSONResponse:
    """The receipt's own status, or what to say when ``durable_status`` found no upload record.

    Audio of a deleted conversation raises, and the upload route turns that into its ordinary
    privacy refusal. Anything not proven deleted still answers "in progress".

    Released apps park the file on the privacy refusal and keep it. ``completed`` is counted but
    never acknowledged: those apps may later delete audio the server cannot prove it holds.
    """
    if status:
        return start_response(status)
    try:
        outcome = await run_blocking(db_executor, store.run, lambda tx: _classify(tx, uid, content_id, job_id))
    except BatchPrivacyBlocked:
        ORPHANED_RECEIPTS.labels('erased').inc()
        raise
    except Exception as error:
        logger.warning('event=batch_orphaned_receipt outcome=read_failed exception_type=%s', type(error).__name__)
        outcome = 'read_failed'
    ORPHANED_RECEIPTS.labels(outcome).inc()
    return sync_content_in_progress_response(job_id)
