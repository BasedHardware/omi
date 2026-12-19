"""Authenticated reconciliation of a sparse multipart before normal sync admission."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.capture import shared_receipts as receipts
from utils.capture.coverage_endpoint import limit_capture_query
from utils.executors import db_executor, run_blocking, storage_executor
from utils.other import endpoints as auth
from utils.sync import capture_receipt_telemetry

router = APIRouter()


class SparseFile(receipts.ReceiptQuery):
    name: str = Field(pattern=r'^[a-zA-Z0-9_.-]{1,255}$')
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


class SharedCaptureReceiptResponse(BaseModel):
    version: Literal[1] = 1
    ranges: list[tuple[int, int]]


@router.post('/v2/capture-receipts', response_model=SharedCaptureReceiptResponse)
async def probe(query: receipts.ReceiptQuery, uid: str = Depends(auth.get_current_user_uid)):
    await run_blocking(db_executor, limit_capture_query, uid)
    try:
        return {'version': 1, 'ranges': await run_blocking(storage_executor, receipts.probe, uid, query)}
    except BatchPrivacyBlocked:
        raise HTTPException(403, 'Capture unavailable')


def expand(uid, conversation, descriptor, files):
    q = SparseFile.model_validate_json(descriptor)
    if len(files) != 1 or q.conversation != conversation or files[0].filename != q.name:
        raise ValueError('receipt target mismatch')
    if not receipts.check_read(uid, conversation):
        raise ValueError('capture unavailable')
    member = files[0]
    if member.size is None or not 0 < member.size <= receipts.MAX_BYTES:
        raise ValueError('wire file exceeds bound')
    sparse = member.file.read(receipts.MAX_BYTES + 1)
    original = receipts.recover(uid, q, sparse, q.sha256)
    if not receipts.check_read(uid, conversation):
        raise ValueError('capture unavailable')
    member.file.seek(0)
    member.file.write(original)
    member.file.truncate()
    member.file.seek(0)
    member.size = len(original)
    receipts.BORROWED.inc(len(original) - len(sparse))


async def expand_upload(
    files: Annotated[list[UploadFile], File()],
    descriptor: Annotated[str, Header(alias='X-Omi-Shared-Receipt', max_length=1024)],
    conversation_id: Annotated[str, Query()],
    uid: str = Depends(auth.get_current_user_uid),
):
    # A separate route prevents a mixed-version server from admitting sparse bytes as audio.
    try:
        await run_blocking(db_executor, limit_capture_query, uid)
    except HTTPException as error:
        if getattr(error, 'status_code', None) == 503:
            # The pre-handler limiter exits before the endpoint and its 503 is
            # otherwise unmarked. Name it for SCA-7276 attribution; the raised
            # response itself is unchanged.
            capture_receipt_telemetry.mark(error, reason='coverage_limiter_unavailable', branch='limiter', memo='-')
        raise
    try:
        await run_blocking(storage_executor, expand, uid, conversation_id, descriptor, files)
    except BatchPrivacyBlocked:
        raise HTTPException(403, 'Capture unavailable')
    except Exception as error:
        # No job has been created. Only this typed miss authorizes full-wire retry.
        raise HTTPException(409, 'Capture receipt unavailable', headers={'X-Omi-Shared-Receipt': 'miss'}) from error
