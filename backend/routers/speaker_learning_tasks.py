"""Dark backend-sync target for opcode 105 and applied audio projection wakes."""

import logging
import os
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError, field_validator

from config.backend_sync_callers import LEARNING_CALLER_ENV
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.cloud_tasks import verify_configured_cloud_tasks_oidc
from utils.conversations.speaker_identity_retry import schedule_completed_identity_retries
from utils.executors import db_executor, run_blocking
from utils.speaker_learning_jobs import run_authorized_person_learning, run_speaker_learning_jobs

router = APIRouter()
logger = logging.getLogger(__name__)

PATH = '/v1/speaker-learning-jobs/run'
QUEUE = 'speaker-learning'
MAX_BODY_BYTES = 32 * 1024
_http_total = Counter('speaker_learning_task_http_total', 'Speaker learning task responses', ['code'])
_invalid_total = Counter('speaker_learning_task_invalid_total', 'Authenticated invalid speaker learning payloads')
DocumentID = Annotated[str, StringConstraints(min_length=1, pattern=r'^[^/]+$')]


class TaskSubject(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    v: Literal[1]
    uid: DocumentID
    conversation_id: DocumentID

    @field_validator('uid', 'conversation_id')
    @classmethod
    def valid_document_id(cls, value: str) -> str:
        if value in {'.', '..'} or not value.strip() or len(value.encode('utf-8')) > 1500:
            raise ValueError('invalid document id')
        return value

    @field_validator('v', mode='before')
    @classmethod
    def integer_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError('version must be an integer')
        return value


class ProjectionRetry(TaskSubject):
    kind: Literal['retry']


class Learn(TaskSubject):
    kind: Literal['learn']
    person_id: DocumentID
    segment_ids: Annotated[list[str], Field(min_length=1, max_length=200)]
    sample_rate: Annotated[int, Field(ge=8000, le=48000)]

    @field_validator('person_id')
    @classmethod
    def valid_person_id(cls, value: str) -> str:
        return cls.valid_document_id(value)

    @field_validator('segment_ids')
    @classmethod
    def segment_byte_limit(cls, values: list[str]) -> list[str]:
        if any(not 1 <= len(value.encode('utf-8')) <= 128 for value in values):
            raise ValueError('invalid segment id size')
        return values


_payload = TypeAdapter(Annotated[Learn | ProjectionRetry, Field(discriminator='kind')])


def _verify_learning_task(request: Request) -> None:
    if os.getenv('SPEAKER_LEARNING_TASKS_ENABLED') != 'true':
        _http_total.labels('403').inc()
        raise HTTPException(status_code=403, detail='Speaker learning task dispatch disabled')
    audience = os.getenv('SPEAKER_LEARNING_TASKS_HANDLER_URL', '')
    try:
        target = urlsplit(audience)
        if (
            target.scheme != 'https'
            or not target.hostname
            or target.path != PATH
            or target.query
            or target.fragment
            or target.username is not None
            or request.headers.get('x-cloudtasks-queuename') != QUEUE
        ):
            raise HTTPException(status_code=403, detail='Unexpected speaker learning queue or audience')
        verify_configured_cloud_tasks_oidc(
            request,
            audience=audience,
            invoker_sa=os.getenv(LEARNING_CALLER_ENV, ''),
            log_failure=False,
        )
    except (HTTPException, ValueError):
        _http_total.labels('403').inc()
        raise HTTPException(status_code=403, detail='Speaker learning task authentication failed') from None


async def _read_payload(request: Request) -> Learn | ProjectionRetry:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise ValueError('payload too large')
        body.extend(chunk)
    return _payload.validate_json(body)


def _respond(outcome: str, status_code: int = 200) -> JSONResponse:
    _http_total.labels(str(status_code)).inc()
    return JSONResponse({'outcome': outcome}, status_code=status_code)


@router.post('/v1/speaker-learning-jobs/run', include_in_schema=False, dependencies=[Depends(_verify_learning_task)])
async def run_speaker_learning_task(request: Request) -> JSONResponse:
    try:
        payload = await _read_payload(request)
    except (ValidationError, ValueError):
        # Cloud Tasks retries all non-2xx responses. Discard a permanently invalid
        # authenticated hint with a separate outcome counter and no ledger access.
        _invalid_total.inc()
        return _respond('invalid_payload')

    try:
        if await run_blocking(db_executor, account_deletion_blocks_user_work, payload.uid, fresh=True):
            return _respond('account_blocked')
        if isinstance(payload, Learn):
            outcome = await run_authorized_person_learning(
                payload.uid,
                payload.person_id,
                payload.conversation_id,
                payload.segment_ids,
                sample_rate=payload.sample_rate,
                task_delivery=True,
            )
        else:
            outcome = await run_speaker_learning_jobs(payload.uid, payload.conversation_id, task_delivery=True)
            if outcome in {'pending', 'timeout'}:
                return _respond(outcome, 503)
            schedule_completed_identity_retries(payload.uid, {payload.conversation_id})
            outcome = outcome or 'complete'
    except Exception as error:
        logger.warning('speaker learning task interrupted exception_type=%s', type(error).__name__)
        return _respond('interrupted', 503)
    if outcome in {'pending', 'timeout'}:
        return _respond(outcome, 503)
    return _respond(outcome)
