"""Keep what an Omi recorded before its owner had an account out of conversations.

An Omi whose clock was never set still records. The app names such a file with an
estimated start and marks it (``clock_run``). Nobody can connect an Omi before
creating an account, so a start before the account existed is not the owner's
recording. The estimate is never earlier than the truth; a clock restored after a
reset is stale, but not older than the last time a phone set it. Such an upload is
stored and acknowledged. It is not transcribed, uses no minutes and makes no
conversation. Any doubt lets the upload through.

The first connection itself is not used as the limit: the server can hear of it late
(offline, a failed request), and the owner's first hours would then be hidden.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

from fastapi.responses import JSONResponse

from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from database import sync_capture_clock, users as users_db
from models.conversation_enums import ConversationSource
from utils.batch_pipeline.intake_support import sync_unavailable_response
from utils.capture.batch_coverage import covered_response
from utils.executors import run_blocking, sync_executor
from utils.other.storage import archive_capture_bytes, filename_provenance
from utils.sync.capture_clock import is_early_capture_time
from utils.sync.clock_run import capture_clock_run_from_path
from utils.sync.files import get_timestamp_from_path
from utils.sync.record_token_lease import receipt_replayed

logger = logging.getLogger(__name__)


def may_predate_connection(names: Sequence[str], source: ConversationSource) -> bool:
    """Whether every file is an Omi recording with an estimated start. Reads nothing."""
    return (
        source == ConversationSource.omi
        and bool(names)
        and all(capture_clock_run_from_path(name) for name in names)
        and not any(is_early_capture_time(get_timestamp_from_path(name)) for name in names)
    )


def predates_account(uid: str, paths: Sequence[str]) -> bool:
    """Whether every start is before the account existed, whatever the phone and server clocks disagree by."""
    try:
        limit = sync_capture_clock.account_created_at(uid) - CLOCK_SKEW_SECONDS
    except Exception as error:
        logger.warning('event=pre_connection_gate outcome=unknown_account exception_type=%s', type(error).__name__)
        return False
    return all(get_timestamp_from_path(path) < limit for path in paths)


def store_if_before_account(uid: str, paths: Sequence[str], received_at: float) -> bool:
    """Store the originals when all of them predate the account."""
    if not predates_account(uid, paths):
        return False
    if not users_db.get_user_private_cloud_sync_enabled(uid):
        return False
    for path in paths:
        details = {
            **filename_provenance(path),
            'reason': 'before_account_created',
            'received_at': str(int(received_at)),
            'consent_state': 'private_cloud_sync_enabled',
            'consent_scope': 'cloud_audio_storage',
        }
        archive_capture_bytes(uid, Path(path).read_bytes(), 'raw-sync', Path(path).name, details)
    logger.info('event=sync_ingest outcome=before_account_created files=%d', len(paths))
    return True


async def answer(uid: str, paths: Sequence[str], source: ConversationSource, received_at: float) -> JSONResponse | None:
    """The finished answer for a stored upload, or None to go on with an ordinary one."""
    if not may_predate_connection(paths, source):
        return None
    try:
        stored = await run_blocking(sync_executor, store_if_before_account, uid, paths, received_at)
    except Exception as error:
        logger.warning('event=pre_connection_gate outcome=retry exception_type=%s', type(error).__name__)
        return sync_unavailable_response('pre_connection_gate')
    if not stored:
        return None
    # The originals are safe, so the custody wrapper must not ask the phone to send them again.
    receipt_replayed()
    return covered_response()
