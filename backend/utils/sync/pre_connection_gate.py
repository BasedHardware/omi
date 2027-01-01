"""Keep what an Omi recorded before its owner had an account out of conversations.

An Omi whose clock was never set still records. The app names such a file with an
estimated start and marks it (``clock_run``). Nobody can connect an Omi before
creating an account, so sound from the last hours before the account existed is
taken as not from this account's use of it. Such an upload is stored and acknowledged before
any limit is read. It is not transcribed, uses no minutes, waits for none and makes no
conversation. Any doubt lets the upload through.

An estimate can be too early: an Omi that still holds dated sound from an earlier use
counts on from that old date. ``WINDOW_SECONDS`` lets most of those through.

The first connection is not used as the limit: the server can hear of it late
(offline, a failed request), and the owner's first hours would then be hidden.

Known limits, where the owner's own sound is stored and not shown: an Omi that still holds
older dated sound, when that date plus the unread sound after it lands inside the window;
a phone clock slow by more than the allowed skew, for as long after the account began as
the clock is slow beyond it; and a person who made a new account (the old one deleted, or
another way to sign in) and brings sound from the hours before it.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from fastapi import UploadFile
from fastapi.responses import JSONResponse

from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from database import sync_capture_clock, users as users_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from models.conversation_enums import ConversationSource
from utils.batch_pipeline.intake_support import sync_unavailable_response
from utils.capture.batch_coverage import covered_response
from utils.executors import run_blocking, sync_executor
from utils.other.storage import archive_capture_bytes, filename_provenance
from utils.sync.capture_clock import is_early_capture_time
from utils.sync.clock_run import capture_clock_run_from_path
from utils.sync.files import detect_source_from_filenames, get_timestamp_from_path
from utils.sync.recovery_source import recovery_source_conversation

logger = logging.getLogger(__name__)

# 99.8% of such sound was dated less than 12 hours before the account (453 new accounts, December 2026).
WINDOW_SECONDS = 12 * 3600
BEFORE_ACCOUNT_REASON = 'before_account_created'


def estimated_starts(names: Sequence[str]) -> list[float]:
    """The start of every file when all are Omi recordings with an estimated one, else nothing. Reads nothing."""
    if not names or len(set(names)) != len(names) or any('/' in name or '\\' in name for name in names):
        return []
    if not all(name.endswith('.bin') and capture_clock_run_from_path(name) for name in names):
        return []
    if detect_source_from_filenames(list(names)) != ConversationSource.omi:
        return []
    try:
        starts = [float(get_timestamp_from_path(name)) for name in names]
    except (IndexError, ValueError):
        return []
    return [] if any(is_early_capture_time(start) for start in starts) else starts


def predate_account(uid: str, starts: Sequence[float]) -> bool:
    try:
        created = sync_capture_clock.account_created_at(uid)
    except Exception as error:
        logger.warning('event=pre_connection_gate outcome=unknown_account exception_type=%s', type(error).__name__)
        return False
    return all(created - WINDOW_SECONDS <= start < created - CLOCK_SKEW_SECONDS for start in starts)


def store_if_before_account(
    uid: str, files: Sequence[UploadFile], starts: Sequence[float], conversation_id: str | None, received_at: float
) -> bool:
    """Store the originals when all of them predate the account."""
    if not predate_account(uid, starts) or not users_db.get_user_private_cloud_sync_enabled(uid):
        return False
    try:
        recovery_source_conversation(uid, conversation_id)
    except BatchPrivacyBlocked:
        return False  # The conversation was deleted. The ordinary upload has the answer for that.
    for file in files:
        name = file.filename or ''
        details = {
            **filename_provenance(name),
            'reason': BEFORE_ACCOUNT_REASON,
            'received_at': str(int(received_at)),
            'consent_state': 'private_cloud_sync_enabled',
            'consent_scope': 'cloud_audio_storage',
            # Deleting the conversation the phone meant deletes its originals too. The custody mark makes the
            # writer check for that deletion again after the write.
            **(
                {'conversation_id': conversation_id, 'custody_schema': 'audio_custody_v1'}
                if conversation_id and len(conversation_id) <= 128
                else {}
            ),
        }
        file.file.seek(0)
        archive_capture_bytes(uid, file.file.read(), 'raw-sync', name, details)
    logger.info('event=sync_ingest outcome=before_account_created files=%d', len(files))
    return True


async def answer(
    uid: str, files: Sequence[UploadFile], conversation_id: str | None, received_at: float
) -> JSONResponse | None:
    """The finished answer for a stored upload, or None to go on with an ordinary one."""
    starts = estimated_starts([file.filename or '' for file in files])
    if not starts:
        return None
    try:
        stored = await run_blocking(
            sync_executor, store_if_before_account, uid, files, starts, conversation_id, received_at
        )
    except Exception as error:
        logger.warning('event=pre_connection_gate outcome=retry exception_type=%s', type(error).__name__)
        return sync_unavailable_response('pre_connection_gate')
    if stored:
        return covered_response(disposition='stored')
    for file in files:
        file.file.seek(0)
    return None
