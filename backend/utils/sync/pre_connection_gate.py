"""Keep what an Omi recorded before its first connection out of conversations.

An Omi whose clock was never set still records. The app then names the file with an
estimated start, "now minus everything unread", and marks it (``clock_run``). Less
time can never have passed than was recorded since, so the estimate is never earlier
than the truth: a start before the account first used an Omi proves the sound is
older than that. Such an upload is stored and acknowledged. It is not transcribed,
uses no minutes and makes no conversation. Any doubt lets the upload through.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

from fastapi.responses import JSONResponse

from database import device_pairing_state, users as users_db
from models.conversation_enums import ConversationSource
from utils.batch_pipeline.intake_support import sync_unavailable_response
from utils.capture.batch_coverage import covered_response
from utils.executors import run_blocking, sync_executor
from utils.other.storage import archive_capture_bytes, filename_provenance
from utils.sync.capture_clock import is_early_capture_time
from utils.sync.clock_run import capture_clock_run_from_path
from utils.sync.files import get_timestamp_from_path

logger = logging.getLogger(__name__)

# The app sets the Omi's clock a moment before the server first hears of it.
MARGIN_SECONDS = 60


def may_predate_connection(names: Sequence[str], source: ConversationSource) -> bool:
    """Whether every file is an Omi recording with an estimated start. Reads nothing."""
    return (
        source == ConversationSource.omi
        and bool(names)
        and all(capture_clock_run_from_path(name) for name in names)
        and not any(is_early_capture_time(get_timestamp_from_path(name)) for name in names)
    )


def store_if_before_first_use(uid: str, paths: Sequence[str], received_at: float) -> bool:
    """Store the originals when all of them predate the account's first Omi use."""
    first_use = device_pairing_state.read_first_omi_use(uid)
    if first_use is None:
        return False
    limit = first_use.timestamp() - MARGIN_SECONDS
    if not all(get_timestamp_from_path(path) < limit for path in paths):
        return False
    if not users_db.get_user_private_cloud_sync_enabled(uid):
        return False
    for path in paths:
        details = {
            **filename_provenance(path),
            'reason': 'before_first_connection',
            'received_at': str(int(received_at)),
            'consent_state': 'private_cloud_sync_enabled',
            'consent_scope': 'cloud_audio_storage',
        }
        archive_capture_bytes(uid, Path(path).read_bytes(), 'raw-sync', Path(path).name, details)
    logger.info('event=sync_ingest outcome=before_first_connection files=%d', len(paths))
    return True


async def answer(uid: str, paths: Sequence[str], source: ConversationSource, received_at: float) -> JSONResponse | None:
    """The finished answer for a stored upload, or None to go on with an ordinary one."""
    if not may_predate_connection(paths, source):
        return None
    try:
        stored = await run_blocking(sync_executor, store_if_before_first_use, uid, paths, received_at)
    except Exception as error:
        logger.warning('event=pre_connection_gate outcome=retry exception_type=%s', type(error).__name__)
        return sync_unavailable_response('pre_connection_gate')
    return covered_response() if stored else None
