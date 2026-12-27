"""Admin endpoint for thumbs-down event context.

The `X-Admin-Key` header must match the backend `ADMIN_KEY`, the same gate
`fair_use_admin` uses.

The endpoint decrypts one event's context window per request without persisting
it. Historical reports contain pointer windows that this endpoint can reuse.
"""

import hashlib
import logging
from datetime import date as date_cls, datetime
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

import database.feedback as feedback_db
from models.feedback import FeedbackContextHydrated
from utils.admin_key import has_valid_admin_key
from utils.feedback_context import hydrate_context

logger = logging.getLogger(__name__)

router = APIRouter()


def _verify_admin_key(
    x_admin_key: str = Header(..., alias='X-Admin-Key'),
    x_admin_user: Optional[str] = Header(default=None, alias='X-Admin-User'),
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
) -> str:
    """Constant-time admin key check. Returns the identity to log.

    `ADMIN_KEY` is one shared secret, so its hash identifies the *deployment*,
    not the person — an audit line carrying only that cannot say which admin
    read a user's chat, which is the whole point of auditing this route.
    admin.omi.me therefore forwards the caller's Firebase uid as `X-Admin-User`
    alongside the key, server-side, after it has already verified that uid
    against `adminData/{uid}`. The uid is untrusted on its own (anything
    holding the key could set it) but it is not a second gate — it is the
    attribution that makes an authorized read traceable to a person.
    """
    if not has_valid_admin_key(x_admin_key, request):
        raise HTTPException(status_code=403, detail='Invalid admin key')
    key_id = hashlib.sha256(x_admin_key.encode()).hexdigest()[:8]
    if x_admin_user:
        return f'admin:{key_id}/{x_admin_user[:64]}'
    return f'admin:{key_id}/unattributed'


def _parse_date(value: str) -> date_cls:
    """Parse a report date, rejecting anything that is not a real date.

    Returns the `date` rather than the caller's string on purpose: report
    documents are keyed by canonical `YYYY-MM-DD`, and `strptime` happily
    accepts unpadded `2026-9-1`. Looking a report up by the raw input would
    then 404 against a report that exists. Callers use `.isoformat()`.
    """
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except ValueError:
        raise HTTPException(status_code=400, detail='date must be YYYY-MM-DD')


@router.get(
    '/v1/admin/feedback/events/{event_id}/context',
    tags=['admin'],
    response_model=FeedbackContextHydrated,
)
def get_feedback_event_context(
    event_id: str,
    report_date: Optional[str] = Query(
        default=None,
        description='Report containing this event. Given, the stored pointer window is reused.',
    ),
    admin_id: str = Depends(_verify_admin_key),
):
    """Decrypt and return the conversation around one thumbs-down.

    This is the only endpoint that returns user conversation text. Each call is
    logged with the event id and the admin key hash, so reads of user chat are
    attributable after the fact.
    """
    event = feedback_db.get_feedback_event(event_id)
    # A rating kept after account deletion has no owner or target to open.
    if event is None or event.uid is None or event.target_id is None:
        raise HTTPException(status_code=404, detail=f'No feedback event {event_id}')

    pointer = None
    if report_date:
        report = feedback_db.get_report(_parse_date(report_date).isoformat())
        if report:
            pointer = next((e.context for e in report.entries if e.event.id == event_id), None)

    if pointer is None:
        # No stored window (event outside any report, or a report predating a
        # window-shape change) — resolve it live so the route still answers.
        from utils.feedback_context import resolve_context

        pointer = resolve_context(
            event.uid,
            event.target_kind,
            event.target_id,
            chat_session_id=event.chat_session_id,
        )
        pointer.event_id = event_id

    logger.info(
        f'{admin_id} read feedback context for event {event_id} (uid hash {hashlib.sha256(event.uid.encode()).hexdigest()[:8]})'
    )
    return hydrate_context(pointer)
