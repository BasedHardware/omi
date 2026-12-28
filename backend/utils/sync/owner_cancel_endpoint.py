"""``DELETE /v2/sync-local-files/{job_id}``: the owner deletes an uploaded recording that has not
been transcribed, and its server copy is erased. Mounted by ``routers.sync``; the fence and
erasure live in ``utils.batch_pipeline.owner_cancel``.
"""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from config import sync_owner_cancel
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_shadow_hook import shadow_from_env
from database.batch_pipeline_store import FirestoreStore
from database.legal_holds import destructive_operation_gate
from models.sync_job_status import SyncJobCancelResponse
from utils.batch_pipeline import owner_cancel
from utils.batch_pipeline.go_engine import GO_STATUS_PREFIX
from utils.metrics import OMI_SYNC_OWNER_CANCEL_TOTAL
from utils.sync.admission_responses import privacy_blocked_response
from utils.other import endpoints as auth
from utils.sync.poll_limit import SYNC_POLL_WINDOW_SECONDS, admit_sync_job_poll
from utils.sync.stage import current_stage

router = APIRouter()


# Erasure and the legacy cap-hold store load on first use: routers.sync imports this module, and
# its import-isolated test harnesses stub the storage and Firestore packages they pull in.
def FirestoreEraser(namespace: str):  # noqa: N802 - stands in for the class at its call site
    from utils.batch_pipeline.owner_cancel_erase import FirestoreEraser as eraser

    return eraser(namespace)


def FirestoreLegacyStore():  # noqa: N802
    from utils.sync.owner_cancel_legacy import FirestoreLegacyStore as store

    return store()


# A same-account deletion holding the gate is short; the phone retries a busy answer from its tombstone.
OWNER_CANCEL_GATE_WAIT_SECONDS = 5.0
_GATE_ERRORS = frozenset(
    {'DestructiveGateTakeover', 'DestructiveOperationInProgress', 'LegalHoldActive', 'LegalHoldAuthorityUnavailable'}
)


def _refusal(status_code: int, code: str, message: str, retry_after: int | None = None) -> JSONResponse:
    """``detail`` carries the bounded machine code the app's typed client reads."""
    headers = {'Retry-After': str(retry_after)} if retry_after else None
    return JSONResponse(
        status_code=status_code, headers=headers, content={'code': code, 'detail': code, 'message': message}
    )


def _cancel(uid: str, job_id: str, *, erase: bool) -> owner_cancel.CancelResult:
    namespace = f'batch_pipeline_{current_stage()}'
    return owner_cancel.cancel_owner_upload(
        uid,
        job_id,
        store=shadow_from_env(FirestoreStore(namespace)),
        eraser=FirestoreEraser(namespace),
        legacy=FirestoreLegacyStore(),
        erase=erase,
    )


def _disabled() -> JSONResponse:
    return _refusal(503, 'sync_job_cancel_disabled', 'Deleting server copies is paused; retry later', 3600)


def _processing() -> JSONResponse:
    return _refusal(409, 'sync_job_processing', 'The recording is being processed; retry later', 300)


@router.delete('/v2/sync-local-files/{job_id}', response_model=SyncJobCancelResponse, response_model_exclude_none=True)
def cancel_sync_upload(job_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """Owner deletes an uploaded recording that has not been transcribed; its server copy is erased.

    Batch (``bp_``) uploads and legacy uploads held in cap holds are both covered. Idempotent. Wrong-owner,
    unknown and legacy handles share the ``not_found`` answer. The request is recorded even when only part of
    the upload can be erased now. Some uploads are erased whole or left alone: then the answer is 409
    ``sync_job_processing`` and nothing is recorded (see ``utils.batch_pipeline.owner_cancel``). ``cancelled`` means
    that no text of the upload is in a conversation and none will be; ``erasure`` is ``pending`` until its server copy
    is gone (ask again later). While some text is in a conversation, or the upload has several files or is a legacy one, and the rest is not settled yet, the answer is 409
    ``sync_job_processing`` (retry later). ``already_processed`` means that every other piece is stopped and there
    is nothing to ask again; a completed upload answers it at once and is not changed.
    Transcripts already in a conversation are never deleted here and are named by their conversations, and
    original audio that may belong to one stays with it. Coalesced uploads and live handoffs answer
    409 ``sync_job_not_cancellable`` and nothing is recorded. A ``bp_go_`` handle always answers 409
    ``sync_job_processing``, and nothing is recorded either.
    Erasure runs under the account destructive-operation gate. Where the account's data may not be erased, the
    request for an upload of one file is still recorded and the upload stopped, unless a part of it waited for the
    monthly allowance; the answers are those of an unfinished erasure.
    """
    if not admit_sync_job_poll(uid):
        raise HTTPException(
            status_code=429,
            detail='Sync job polling too frequent; retry later',
            headers={'Retry-After': str(SYNC_POLL_WINDOW_SECONDS)},
        )
    if not sync_owner_cancel.enabled():
        return _disabled()
    if job_id.startswith(GO_STATUS_PREFIX):
        # Workerd's queue holds these uploads. There is no lookup here, so the answer tells nothing about the
        # handle. The phone keeps the request and repeats it.
        OMI_SYNC_OWNER_CANCEL_TOTAL.labels(queue='go', outcome='in_progress').inc()
        return _processing()
    try:
        try:
            with destructive_operation_gate(
                uid, kind='audio_conversation_deletion', wait_seconds=OWNER_CANCEL_GATE_WAIT_SECONDS
            ):
                result = _cancel(uid, job_id, erase=True)
        except RuntimeError as error:
            if type(error).__name__ != 'LegalHoldActive':
                raise
            result = _cancel(uid, job_id, erase=False)
    except owner_cancel.CancelDisabled:
        return _disabled()
    except BatchPrivacyBlocked as error:
        return privacy_blocked_response(error)
    except RuntimeError as error:
        if type(error).__name__ not in _GATE_ERRORS:
            raise
        from utils.other.account_gate_http import account_gate_busy_http_exception

        raise account_gate_busy_http_exception() from error
    if result.outcome is owner_cancel.Outcome.IN_PROGRESS:
        return _processing()
    if result.outcome is owner_cancel.Outcome.NOT_CANCELLABLE:
        message = 'This upload will be processed; delete its conversation afterwards'
        return _refusal(409, 'sync_job_not_cancellable', message)
    return {
        'job_id': job_id,
        'outcome': result.outcome.value,
        'erasure': result.erasure,
        'conversation_ids': list(result.conversation_ids),
    }
