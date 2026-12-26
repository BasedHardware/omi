"""The account's first Omi recording, looked up once and stored on ``users/{uid}`` with the time of the look.

``first_omi_use:look:{uid}``  one look per account and hour; SET NX, TTL 1 h
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

from google.cloud.firestore_v1 import transactional

from database import redis_db
from database._client import get_firestore_client, run_transactional
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.notifications import OMI_DEVICE_SOURCES
from models.pre_pairing_quarantine import (
    FIRST_USE_CHECKED_FIELD,
    FIRST_USE_FIELD,
    NEW_PAIRING_WINDOW,
    is_pre_pairing_quarantined,
    utc_datetime,
)
from models.recorded_span import RecordedClock

logger = logging.getLogger(__name__)

LOOK_TTL_SECONDS = 60 * 60
_ROWS = 300
_TIMEOUT_SECONDS = 10.0
_PENDANT_SOURCES = (*OMI_DEVICE_SOURCES, 'sdcard')
_GUESSED_CLOCKS = (RecordedClock.estimated_device.value, RecordedClock.imported.value)


def first_trusted_omi_use(user_ref: Any) -> datetime | None:
    """When the account's oldest Omi recording started, among those with a trusted clock and no quarantine mark.

    A recording that arrived more than a day after it started is left out: it may come from the Omi's earlier owner.
    """
    docs = (
        user_ref.collection('conversations')
        .order_by('created_at')
        .select(
            [
                'source',
                'started_at',
                'created_at',
                'arrival_at',
                'capture_time_trust',
                'clock',
                'pre_pairing_quarantined',
                'home_hidden_reason',
            ]
        )
        .limit(_ROWS)
        .stream(timeout=_TIMEOUT_SECONDS, retry=FIRESTORE_NO_RETRY)
    )
    starts: list[datetime] = []
    for doc in docs:
        row = doc.to_dict() or {}
        started = utc_datetime(row.get('started_at')) or utc_datetime(row.get('created_at'))
        arrived = utc_datetime(row.get('arrival_at')) or utc_datetime(row.get('created_at'))
        if (
            started is None
            or arrived is None
            or arrived - started > NEW_PAIRING_WINDOW
            or row.get('source') not in _PENDANT_SOURCES
            or row.get('capture_time_trust') == 'untrusted'
            or row.get('clock') in _GUESSED_CLOCKS
            or is_pre_pairing_quarantined(row)
        ):
            continue
        starts.append(started)
    return min(starts) if starts else None


def claim_look(uid: str) -> bool:
    """Take the account's one look of the hour. No Redis, no look."""
    return bool(redis_db.r.set(f'first_omi_use:look:{uid}', '1', nx=True, ex=LOOK_TTL_SECONDS))


def remember_first_omi_use(uid: str, *, firestore_client: Any = None) -> None:
    """Store the first use with the time of the look, once per account.

    A look that fails or finds nothing stores nothing, and the next one may run an hour later.
    """
    try:
        if not claim_look(uid):
            return
        client = firestore_client if firestore_client is not None else get_firestore_client()
        user_ref = client.collection('users').document(uid)
        known = user_ref.get(
            field_paths=[FIRST_USE_CHECKED_FIELD], timeout=_TIMEOUT_SECONDS, retry=FIRESTORE_NO_RETRY
        ).to_dict()
        if known is None or known.get(FIRST_USE_CHECKED_FIELD):
            return
        first_use = first_trusted_omi_use(user_ref)
        if first_use is None:
            return

        @transactional
        def _store(transaction):
            snapshot = user_ref.get(field_paths=[FIRST_USE_CHECKED_FIELD], transaction=transaction)
            if snapshot.exists and not (snapshot.to_dict() or {}).get(FIRST_USE_CHECKED_FIELD):
                # The time of this write, so that whatever was compared before it keeps its answer.
                transaction.update(
                    user_ref, {FIRST_USE_FIELD: first_use, FIRST_USE_CHECKED_FIELD: datetime.now(timezone.utc)}
                )

        run_transactional(client, _store, transient=True)
    except Exception as error:
        logger.warning('event=first_omi_use outcome=failed error=%s', type(error).__name__)
