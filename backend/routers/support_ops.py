"""Internal support operator API, served only by ``support_api.py`` (never by ``main.py``).

Every route except ``/v1/support/health`` requires a verified Google OIDC caller
(``utils.support_api_auth``) and an operator context (ticket, actor, reason,
agent). Each request writes ``support_actions/{id}`` through
``database.support_actions.record_action`` before it reads or writes customer
data; if that write fails the request answers 503 and does nothing.

The handlers are the same ones ``scripts/support/ops.py`` runs
(``utils/support/*``); this module only adapts HTTP requests to them. Writes are
dry runs unless the body says ``"apply": true``.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query
from firebase_admin import auth
from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, ValidationError

from config.plan_catalog import allocation_limit
from database import conversations, fair_use, legal_holds, support_actions, user_usage, users
from database.conversation_disclosure import disclose
from utils.conversations import media_disclosure
from database.support_actions import ActionContext, ActionRecord
from models.conversation_enums import ConversationStatus
from utils.batch_pipeline.owner_cancel import CancelDisabled
from utils.support import (
    account,
    dsar_export,
    early_recordings,
    held_uploads,
    recovery,
    holds,
    retention,
    transcription_credit,
    uploads,
)
from utils.support_api_auth import OperatorContext, SupportCaller, get_operator_context, get_support_caller
from utils.support_trace import project_support_trace

logger = logging.getLogger(__name__)

router = APIRouter(prefix='/v1/support', tags=['support-ops'], include_in_schema=False)

SERVICE_NAME = 'omi-support-api'
TRACE_ROW_LIMIT = 50
TRACE_MAX_WINDOW = timedelta(days=7)
HEALTH_WINDOW = timedelta(days=30)
HEALTH_RECENT_WINDOW = timedelta(days=7)
# One bounded metadata-only query (field-masked, newest first) for the dossier.
HEALTH_SCAN_LIMIT = 200
# A capture still open or processing this long after it started is reported as stuck.
STUCK_AFTER = timedelta(hours=1)
CONVERSATION_SEGMENT_LIMIT = 2000
_OPEN_STATUSES = frozenset(
    status.value
    for status in (ConversationStatus.in_progress, ConversationStatus.processing, ConversationStatus.merging)
)
_STRUCTURED_FIELDS = ('title', 'overview', 'emoji', 'category')
_CONVERSATION_FIELDS = (
    'id',
    'created_at',
    'started_at',
    'finished_at',
    'status',
    'language',
    'source',
    'discarded',
    'deleted',
    'visibility',
    'postprocessing_status',
)
_SEGMENT_FIELDS = ('id', 'text', 'speaker', 'speaker_id', 'is_user', 'person_id', 'start', 'end')
# Operator errors raised by the shared handlers carry content-free messages meant for the operator.
_COMMAND_ERRORS = (
    holds.HoldCommandError,
    transcription_credit.CreditCommandError,
    early_recordings.EarlyRecordingsCommandError,
    dsar_export.DsarExportError,
    retention.RetentionCheckError,
    held_uploads.HeldUploadError,
    recovery.Refused,
    legal_holds.DestructiveOperationInProgress,
    legal_holds.LegalHoldActive,
    CancelDisabled,
)

Handler = Callable[[argparse.Namespace, ActionContext, ActionRecord], dict[str, Any]]


# --- seams (tests patch these with patch.object) -----------------------------


def _audit_firestore_client() -> Any | None:
    """``None`` lets ``record_action`` resolve the customer data plane."""

    return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- request plumbing ----------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra='forbid')

    apply: bool = False
    approval_id: str | None = Field(default=None, max_length=200)


class HoldPlaceBody(_Body):
    review_by: str | None = None


class HoldReleaseBody(_Body):
    pass


class CreditGrantBody(_Body):
    hours: float | None = None
    seconds: int | None = None
    expires_days: int = transcription_credit.DEFAULT_EXPIRES_DAYS
    allow_partial: bool = False
    namespace: str = transcription_credit.DEFAULT_NAMESPACE


class CreditRevokeBody(_Body):
    grant_id: str = Field(min_length=1, max_length=200)


class EarlyRecordingsOpenBody(_Body):
    recordings: list[str] = Field(min_length=1, max_length=early_recordings.MAX_RECORDINGS)
    sha256: str | None = Field(default=None, max_length=64)


class EarlyRecordingsUndoBody(_Body):
    pass


class HeldUploadCancelBody(_Body):
    job_ids: list[str] = Field(default_factory=list, max_length=held_uploads.MAX_JOBS_PER_CANCEL)
    all_legacy: bool = False
    expected_count: int | None = Field(default=None, ge=0)


class DsarExportBody(_Body):
    approval_note_id: str | None = Field(default=None, max_length=200)
    audio: bool = True
    include_staging_audio: bool = False
    include_speech_profile: bool = False
    readme_note: str | None = Field(default=None, max_length=dsar_export.MAX_README_NOTE_CHARS)
    url_days: int = dsar_export.DEFAULT_URL_DAYS


def _approval(body: _Body, *, required: bool) -> str | None:
    approval_id = (body.approval_id or '').strip() or None
    if required and body.apply and approval_id is None:
        raise HTTPException(status_code=422, detail='approval_id is required when apply is true')
    return approval_id


def _jsonable(value: Any) -> Any:
    """The CLI's own rendering: datetimes and SDK types become strings."""

    return json.loads(json.dumps(value, default=str))


def run_action(
    caller: SupportCaller,
    operator: OperatorContext,
    command: str,
    args: dict[str, Any],
    handler: Handler,
    *,
    apply: bool = False,
    attributes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit first, then run one shared ``utils/support`` handler, then finish the audit record."""

    ctx = ActionContext(
        ticket=operator.ticket,
        actor=operator.actor,
        reason=operator.reason,
        agent=operator.agent,
        apply=apply,
        principal=caller.email,
    )
    record: ActionRecord | None = None
    try:
        with support_actions.record_action(
            ctx,
            command,
            args,
            firestore_client=_audit_firestore_client(),
            attributes={'caller': caller.email, 'service': SERVICE_NAME, **(attributes or {})},
        ) as record:
            result = handler(argparse.Namespace(**args), ctx, record)
    except HTTPException:
        raise
    except support_actions.SupportActionError:
        if record is None:
            raise HTTPException(status_code=503, detail='Support audit unavailable') from None
        logger.error('support_api command=%s outcome=audit_finish_failed action_id=%s', command, record.action_id)
        raise HTTPException(
            status_code=500, detail={'error': 'support_audit_incomplete', 'action_id': record.action_id}
        ) from None
    except _COMMAND_ERRORS as exc:
        raise HTTPException(
            status_code=409,
            detail={'error': str(exc), 'action_id': record.action_id if record else None},
        ) from None
    except Exception as exc:  # noqa: BLE001 - recorded on the audit document; never echo internals
        logger.error(
            'support_api command=%s outcome=failed error_type=%s action_id=%s',
            command,
            type(exc).__name__,
            record.action_id if record else None,
        )
        raise HTTPException(
            status_code=500,
            detail={'error': 'support_action_failed', 'action_id': record.action_id if record else None},
        ) from None
    return _jsonable({'action_id': record.action_id, 'apply': ctx.apply, **result})


def _uid(uid: str) -> str:
    uid = uid.strip()
    if not uid or '/' in uid or len(uid) > 128:
        raise HTTPException(status_code=422, detail='A single account uid is required')
    return uid


# --- read-only projections -----------------------------------------------------


def transcription_usage(uid: str) -> dict[str, Any]:
    """This month's managed transcription use against the plan, as the Firebase lookup reports it."""

    subscription = users.get_user_subscription(uid, read_only=True)
    usage = user_usage.get_monthly_usage_stats(uid, _now())
    stage = fair_use.get_fair_use_state(uid).get('stage', 'none')
    limit = subscription.limits.transcription_seconds
    if limit is None:
        limit = allocation_limit(subscription.plan, 'transcription')
    used = usage.get('transcription_seconds', 0)
    return {
        'plan': getattr(subscription.plan, 'value', subscription.plan),
        'used_seconds': used,
        'limit_seconds': limit,
        'remaining_seconds': None if limit is None else max(0, limit - used),
        'fair_use_stage': stage,
    }


def metadata_rows(uid: str, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    """The support trace query: field-masked lifecycle fields by ``started_at``, newest first, bounded."""

    return conversations.get_conversations(
        uid,
        limit=limit,
        include_discarded=True,
        start_date=start,
        end_date=end,
        date_field='started_at',
        metadata_only=True,
    )


def conversation_health(uid: str) -> dict[str, Any]:
    """Lifecycle counts from one field-masked query of at most ``HEALTH_SCAN_LIMIT`` + 1 documents."""

    now = _now()
    rows = metadata_rows(uid, now - HEALTH_WINDOW, now, HEALTH_SCAN_LIMIT + 1)
    truncated = len(rows) > HEALTH_SCAN_LIMIT
    rows = rows[:HEALTH_SCAN_LIMIT]
    recent_from = now - HEALTH_RECENT_WINDOW
    counts = {
        'last_7d': 0,
        'last_30d': 0,
        'open': 0,
        'stuck': 0,
        'failed': 0,
        'discarded': 0,
        'deleted': 0,
        'completed_without_transcript': 0,
    }
    oldest_stuck: datetime | None = None
    for row in rows:
        started_at = row.get('started_at')
        if not isinstance(started_at, datetime) or 'status' not in row:
            continue
        trace = project_support_trace(row)
        counts['last_30d'] += 1
        counts['last_7d'] += 1 if started_at >= recent_from else 0
        counts['discarded'] += 1 if trace.discarded else 0
        counts['deleted'] += 1 if trace.deleted else 0
        counts['failed'] += 1 if trace.failed else 0
        if row['status'] in _OPEN_STATUSES:
            counts['open'] += 1
            if now - started_at >= STUCK_AFTER:
                counts['stuck'] += 1
                oldest_stuck = started_at if oldest_stuck is None else min(oldest_stuck, started_at)
        if row['status'] == ConversationStatus.completed.value and not trace.has_transcript and not trace.discarded:
            counts['completed_without_transcript'] += 1
    return {
        'window_days': HEALTH_WINDOW.days,
        'scanned': len(rows),
        # Newest first: a truncated scan still counts the most recent conversations exactly.
        'truncated': truncated,
        'oldest_stuck_started_at': oldest_stuck,
        **counts,
    }


def _conversation_view(conversation: dict[str, Any]) -> dict[str, Any]:
    structured = conversation.get('structured') or {}
    postprocessing = conversation.get('postprocessing') or {}
    segments = conversation.get('transcript_segments') or []
    shown = segments[:CONVERSATION_SEGMENT_LIMIT]
    action_items = structured.get('action_items') or []
    return {
        'metadata': {
            **{field: conversation.get(field) for field in _CONVERSATION_FIELDS if field in conversation},
            'postprocessing_status': conversation.get('postprocessing_status', postprocessing.get('status')),
            'audio_files': len(conversation.get('audio_files') or []),
            'transcript_decoded': conversation.get('_recovery_transcript_decoded'),
        },
        'structured': {
            **{field: structured.get(field) for field in _STRUCTURED_FIELDS if field in structured},
            'action_items': [
                {'description': item.get('description'), 'completed': item.get('completed')}
                for item in action_items[:100]
                if isinstance(item, dict)
            ],
        },
        'segments_total': len(segments),
        'segments_truncated': len(segments) > CONVERSATION_SEGMENT_LIMIT,
        'transcript_segments': [
            {field: segment.get(field) for field in _SEGMENT_FIELDS if field in segment}
            for segment in shown
            if isinstance(segment, dict)
        ],
    }


def _parse_window(input_from: str, input_to: str) -> tuple[datetime, datetime]:
    try:
        window_from = datetime.fromisoformat(input_from)
        window_to = datetime.fromisoformat(input_to)
    except ValueError:
        raise HTTPException(status_code=422, detail='ISO-8601 timestamps are required') from None
    if any(stamp.tzinfo is None or stamp.utcoffset() is None for stamp in (window_from, window_to)):
        raise HTTPException(status_code=422, detail='Timezone-aware timestamps are required')
    window_from, window_to = window_from.astimezone(timezone.utc), window_to.astimezone(timezone.utc)
    if not timedelta(0) < window_to - window_from <= TRACE_MAX_WINDOW:
        raise HTTPException(status_code=422, detail='Window must be greater than zero and at most 7 days')
    return window_from, window_to


def _normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if not normalized or ',' in normalized or '*' in normalized:
        raise HTTPException(status_code=422, detail='A single exact email is required')
    try:
        TypeAdapter(EmailStr).validate_python(normalized)
    except ValidationError:
        raise HTTPException(status_code=422, detail='A single exact email is required') from None
    return normalized


# --- routes ----------------------------------------------------------------------


@router.get('/health')
def health() -> dict[str, str]:
    return {
        'status': 'ok',
        'service': SERVICE_NAME,
        'release_sha': os.getenv('OMI_BACKEND_RELEASE_SHA', 'unknown'),
    }


@router.get('/account/resolve')
def resolve_account(
    email: str = Query(...),
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    email = _normalize_email(email)

    def handler(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
        try:
            uid = auth.get_user_by_email(args.email).uid
        except auth.UserNotFoundError:
            record.summary = {'found': False}
            raise HTTPException(status_code=404, detail='Account not found') from None
        record.summary = {'found': True}
        return {'uid': uid}

    return run_action(caller, operator, 'account resolve', {'email': email}, handler)


@router.get('/account/{uid}')
def account_dossier(
    uid: str,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    uid = _uid(uid)

    def handler(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
        dossier = account.summary(args, ctx, record)
        unavailable: list[str] = []
        if dossier['exists']:
            sections: dict[str, Callable[[str], dict[str, Any]]] = {
                'transcription': transcription_usage,
                'transcription_credit': transcription_credit.grants_summary,
                'conversation_health': conversation_health,
            }
            for name, read in sections.items():
                try:
                    dossier[name] = read(args.uid)
                except Exception as exc:  # noqa: BLE001 - one section never hides the rest
                    logger.warning('support_api dossier section=%s error_type=%s', name, type(exc).__name__)
                    dossier[name] = None
                    unavailable.append(name)
        dossier['unavailable_sections'] = unavailable
        record.summary = {**record.summary, 'unavailable_sections': ','.join(unavailable) or None}
        return dossier

    return run_action(caller, operator, 'account dossier', {'uid': uid}, handler)


@router.get('/trace/{uid}')
def trace_account(
    uid: str,
    input_from: str = Query(..., alias='from'),
    input_to: str = Query(..., alias='to'),
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    uid = _uid(uid)
    window_from, window_to = _parse_window(input_from, input_to)

    def handler(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
        documents = metadata_rows(args.uid, args.window_from, args.window_to, TRACE_ROW_LIMIT + 1)
        rows = [project_support_trace(document).model_dump(mode='json') for document in documents[:TRACE_ROW_LIMIT]]
        record.summary = {
            'rows': len(rows),
            'failed': sum(1 for row in rows if row['failed']),
            'truncated': len(documents) > TRACE_ROW_LIMIT,
        }
        return {
            'uid': args.uid,
            'from': args.window_from,
            'to': args.window_to,
            'truncated': len(documents) > TRACE_ROW_LIMIT,
            'rows': rows,
        }

    return run_action(
        caller, operator, 'trace', {'uid': uid, 'window_from': window_from, 'window_to': window_to}, handler
    )


@router.get('/conversation/{uid}/{conversation_id}')
def show_conversation(
    uid: str,
    conversation_id: str,
    customer_consent: bool = Query(default=False),
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    """Decrypt one conversation for a ticket whose customer asked for it to be looked at."""

    if customer_consent is not True:
        raise HTTPException(
            status_code=403, detail='customer_consent=true is required: the customer must ask for this read'
        )
    uid = _uid(uid)
    conversation_id = conversation_id.strip()
    if not conversation_id or '/' in conversation_id or len(conversation_id) > 200:
        raise HTTPException(status_code=422, detail='A single conversation id is required')

    def handler(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
        conversation = conversations.get_conversation(
            args.uid, args.conversation_id, include_transcript_decode_status=True
        )
        if conversation and not media_disclosure.is_visible(args.uid, args.conversation_id, conversation):
            conversation = None
        if conversation:
            conversation = media_disclosure.project_card(args.uid, args.conversation_id, conversation)
        conversation = disclose(args.uid, conversation).row
        if not conversation:
            record.summary = {'found': False}
            raise HTTPException(status_code=404, detail='Conversation not found')
        view = _conversation_view(conversation)
        record.summary = {
            'found': True,
            'segments_total': view['segments_total'],
            'segments_truncated': view['segments_truncated'],
        }
        return {'uid': args.uid, 'conversation_id': args.conversation_id, **view}

    return run_action(
        caller,
        operator,
        'conversation show',
        {'uid': uid, 'conversation_id': conversation_id},
        handler,
        attributes={'conversation_id': conversation_id, 'customer_consent': True},
    )


@router.get('/holds')
def list_holds(
    include_released: bool = Query(default=False, alias='all'),
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(caller, operator, 'hold list', {'all': include_released}, holds.list_holds)


@router.get('/holds/{uid}')
def hold_status(
    uid: str,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(caller, operator, 'hold status', {'uid': _uid(uid)}, holds.status)


@router.post('/holds/{uid}/place')
def hold_place(
    uid: str,
    body: HoldPlaceBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    # Placing a hold only adds protection, so it needs no approval; one given is recorded.
    approval_id = _approval(body, required=False)
    return run_action(
        caller,
        operator,
        'hold place',
        {'uid': _uid(uid), 'review_by': body.review_by},
        holds.place,
        apply=body.apply,
        attributes={'approval_id': approval_id},
    )


@router.post('/holds/{uid}/release')
def hold_release(
    uid: str,
    body: HoldReleaseBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    approval_id = _approval(body, required=True)
    return run_action(
        caller,
        operator,
        'hold release',
        {'uid': _uid(uid)},
        holds.release,
        apply=body.apply,
        attributes={'approval_id': approval_id},
    )


@router.get('/retention/{uid}')
def retention_check(
    uid: str,
    conversation: str | None = Query(default=None, max_length=200),
    month: str | None = Query(default=None, max_length=7),
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    if not conversation and not month:
        raise HTTPException(status_code=422, detail='conversation or month (YYYY-MM) is required')
    if month:
        try:
            datetime.strptime(month, '%Y-%m')
        except ValueError:
            raise HTTPException(status_code=422, detail='month must be YYYY-MM') from None
    return run_action(
        caller,
        operator,
        'retention check',
        {'uid': _uid(uid), 'conversation': conversation, 'month': month},
        retention.check,
    )


@router.get('/credits/{uid}')
def credit_status(
    uid: str,
    namespace: str = Query(default=transcription_credit.DEFAULT_NAMESPACE, max_length=64),
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(
        caller,
        operator,
        'transcription-credit status',
        {'uid': _uid(uid), 'namespace': namespace},
        transcription_credit.status,
    )


@router.post('/credits/{uid}/grant')
def credit_grant(
    uid: str,
    body: CreditGrantBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    approval_id = _approval(body, required=True)
    if (body.hours is None) == (body.seconds is None):
        raise HTTPException(status_code=422, detail='pass exactly one of hours or seconds')
    return run_action(
        caller,
        operator,
        'transcription-credit grant',
        {
            'uid': _uid(uid),
            'hours': body.hours,
            'seconds': body.seconds,
            'expires_days': body.expires_days,
            'allow_partial': body.allow_partial,
            'namespace': body.namespace,
        },
        transcription_credit.grant,
        apply=body.apply,
        attributes={'approval_id': approval_id},
    )


@router.post('/credits/{uid}/revoke')
def credit_revoke(
    uid: str,
    body: CreditRevokeBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    approval_id = _approval(body, required=True)
    return run_action(
        caller,
        operator,
        'transcription-credit revoke',
        {'uid': _uid(uid), 'grant': body.grant_id},
        transcription_credit.revoke,
        apply=body.apply,
        attributes={'approval_id': approval_id},
    )


@router.get('/early-recordings/{uid}')
def early_recordings_status(
    uid: str,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(caller, operator, 'early-recordings status', {'uid': _uid(uid)}, early_recordings.status)


@router.post('/early-recordings/{uid}/open')
def early_recordings_open(
    uid: str,
    body: EarlyRecordingsOpenBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    approval_id = _approval(body, required=True)
    return run_action(
        caller,
        operator,
        'early-recordings open',
        {'uid': _uid(uid), 'recordings': body.recordings, 'sha256': body.sha256},
        early_recordings.open_listed,
        apply=body.apply,
        attributes={'approval_id': approval_id},
    )


@router.post('/early-recordings/{uid}/undo')
def early_recordings_undo(
    uid: str,
    body: EarlyRecordingsUndoBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    # Undoing only closes recordings again, so it needs no approval; one given is recorded.
    approval_id = _approval(body, required=False)
    return run_action(
        caller,
        operator,
        'early-recordings undo',
        {'uid': _uid(uid)},
        early_recordings.undo,
        apply=body.apply,
        attributes={'approval_id': approval_id},
    )


@router.post('/dsar/{uid}/export')
def dsar_export_account(
    uid: str,
    body: DsarExportBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    approval_id = _approval(body, required=True)
    approval_note_id = (body.approval_note_id or '').strip()
    if not approval_note_id:
        # The shared handler records the approval note on the dry run too.
        raise HTTPException(status_code=422, detail='approval_note_id is required')
    if not 1 <= body.url_days <= dsar_export.MAX_URL_DAYS:
        raise HTTPException(status_code=422, detail=f'url_days must be between 1 and {dsar_export.MAX_URL_DAYS}')
    if not body.audio and (body.include_staging_audio or body.include_speech_profile):
        raise HTTPException(
            status_code=422, detail='include_staging_audio and include_speech_profile require audio=true'
        )
    return run_action(
        caller,
        operator,
        'dsar export',
        {
            'uid': _uid(uid),
            'approval': approval_note_id,
            'audio': body.audio,
            'include_staging_audio': body.include_staging_audio,
            'include_speech_profile': body.include_speech_profile,
            'readme_note': body.readme_note,
            'url_days': body.url_days,
        },
        dsar_export.export,
        apply=body.apply,
        attributes={'approval_id': approval_id, 'approval_note_id': approval_note_id},
    )


@router.get('/uploads/{uid}')
def upload_status(
    uid: str,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(caller, operator, 'uploads status', {'uid': _uid(uid)}, uploads.status)


@router.get('/held-uploads/{uid}')
def held_upload_status(
    uid: str,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(caller, operator, 'held-uploads status', {'uid': _uid(uid)}, held_uploads.status)


@router.post('/held-uploads/{uid}/cancel')
def held_upload_cancel(
    uid: str,
    body: HeldUploadCancelBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    """Cancel legacy held uploads for the owner; refused while the account has an active legal hold."""

    approval_id = _approval(body, required=True)
    if body.all_legacy == bool(body.job_ids):
        raise HTTPException(status_code=422, detail='pass job_ids or all_legacy, exactly one')
    if body.all_legacy and body.expected_count is None:
        raise HTTPException(status_code=422, detail='all_legacy needs expected_count from the reviewed listing')
    return run_action(
        caller,
        operator,
        'held-uploads cancel',
        {
            'uid': _uid(uid),
            'job_ids': sorted({job_id.strip() for job_id in body.job_ids if job_id.strip()}),
            'all_legacy': body.all_legacy,
            'expected_count': body.expected_count,
            'approval_id': approval_id,
        },
        held_uploads.cancel,
        apply=body.apply,
        attributes={'approval_id': approval_id},
    )


class RecoveryBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    apply: bool = False
    preview: str | None = None


@router.post('/recovery/{uid}/retry')
def retry_upload(
    uid: str,
    body: RecoveryBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(
        caller,
        operator,
        'recovery retry',
        {'uid': _uid(uid), 'action': 'retry', 'preview': body.preview},
        recovery.recover,
        apply=body.apply,
    )


class RestoreBody(RecoveryBody):
    conversation: str
    customer_consent: bool = False


@router.post('/recovery/{uid}/restore')
def restore_hidden(
    uid: str,
    body: RestoreBody,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(
        caller,
        operator,
        'recovery restore',
        {'uid': _uid(uid), 'action': 'restore', **body.model_dump(exclude={'apply'})},
        recovery.recover,
        apply=body.apply,
    )


@router.get('/recovery/{uid}/storage/{segment}')
def inspect_storage(
    uid: str,
    segment: str,
    operation: str,
    caller: SupportCaller = Depends(get_support_caller),
    operator: OperatorContext = Depends(get_operator_context),
) -> dict[str, Any]:
    return run_action(
        caller,
        operator,
        'recovery storage',
        {'uid': _uid(uid), 'action': 'storage', 'segment': segment, 'operation': operation},
        recovery.recover,
    )
