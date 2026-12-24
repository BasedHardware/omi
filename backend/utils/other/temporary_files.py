"""Chat inputs and import archives in the temporary bucket: keep them under a legal hold, erase them otherwise.

The bucket erases a file about a day after its Custom-Time, and nothing in that rule knows about holds. So the upload
checks the hold, and the delete checks it again. Nothing here may fail the voice message or the import.
"""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from google.api_core.exceptions import Forbidden, NotFound, PreconditionFailed
from google.cloud.storage.retry import DEFAULT_RETRY

from database import legal_holds
from database.account_deletion_operational_holds import (
    LEGAL_HOLD_KEYS,
    OperationalStorageHoldBlocked,
    assert_no_protected_object_hold,
    carries_legal_hold,
    legal_hold_markers,
)
from utils.observability.held_content import record_temporary_file
from utils.observability.reasons import TemporaryFileReason
from utils.other import storage  # storage.py imports this module the same way, so either may load first.

logger = logging.getLogger(__name__)

RPC_SECONDS = 5
HOLD_READ_SECONDS = 3
SHORT_RETRY = DEFAULT_RETRY.with_timeout(RPC_SECONDS)  # A person waits for the upload.
# The hold could not be read. The file outlives the outage, the 6-hourly hold job sees it many times, and it still goes.
UNVERIFIED_LIFE = timedelta(days=7)
RETRYABLE = (TemporaryFileReason.BUSY, TemporaryFileReason.OTHER)


def protect_if_held(uid: str, blob: Any) -> None:
    """Call after the upload. ``hold place`` writes the hold before it lists files, so a hold placed during the upload
    is either read here or finds the file."""
    try:
        if not storage.uses_real_gcs_bucket(blob.bucket):
            return
        try:
            hold = legal_holds.read_legal_hold(uid, timeout=HOLD_READ_SECONDS)
        except Exception as exc:
            logger.warning('temporary file kept longer, hold unreadable error_class=%s', type(exc).__name__)
            blob.custom_time = datetime.now(timezone.utc) + UNVERIFIED_LIFE
            blob.metadata = {'owner_check': 'pending'}
            blob.patch(timeout=RPC_SECONDS)
            record_temporary_file(TemporaryFileReason.UNVERIFIED)
            return
        if hold and hold.get('active') is True:
            _protect(uid, blob, hold)
            record_temporary_file(TemporaryFileReason.PROTECTED)
    except Exception as exc:
        # The delete below checks the hold again, and the 6-hourly hold job covers what both miss.
        logger.warning('temporary file not protected error_class=%s', type(exc).__name__)
        record_temporary_file(TemporaryFileReason.UNPROTECTED)


def delete_temporary_file(bucket: Any, path: str, uid: str, generation: int | None) -> TemporaryFileReason | None:
    """Erase one file, or count why it stays. Never raises. A caller may retry a ``RETRYABLE`` reason."""
    try:
        kept = _delete(bucket, path, uid, generation)
    except (NotFound, PreconditionFailed):
        return None  # Already gone, or a newer upload owns the name.
    except (legal_holds.LegalHoldActive, OperationalStorageHoldBlocked, Forbidden):
        kept = TemporaryFileReason.HOLD  # Storage answers 403 for a held file.
    except (legal_holds.DestructiveOperationInProgress, legal_holds.DestructiveGateTakeover):
        kept = TemporaryFileReason.BUSY
    except Exception as exc:
        logger.warning('temporary file cleanup deferred error_class=%s', type(exc).__name__)
        kept = TemporaryFileReason.OTHER
    if kept:
        record_temporary_file(kept)
    return kept


def _delete(bucket: Any, path: str, uid: str, generation: int | None) -> TemporaryFileReason | None:
    blob = bucket.blob(path)
    if not storage.uses_real_gcs_bucket(bucket):
        blob.delete(**({'if_generation_match': generation} if generation is not None else {}))
        return None
    blob.reload(timeout=RPC_SECONDS, retry=None)
    if generation is not None and int(blob.generation) != generation:
        return None
    hold = legal_holds.read_legal_hold(uid, timeout=HOLD_READ_SECONDS)
    if hold and hold.get('active') is True:
        _protect(uid, blob, hold)
        return TemporaryFileReason.HOLD
    if carries_legal_hold(blob, uid):
        # The hold ended while the upload was protecting the file, so `hold release` did not see the mark.
        blob.metadata = {key: None for key in LEGAL_HOLD_KEYS}
        blob.temporary_hold = False
        blob.patch(if_metageneration_match=blob.metageneration, timeout=RPC_SECONDS, retry=SHORT_RETRY)
    assert_no_protected_object_hold(blob)
    if blob.temporary_hold:
        return TemporaryFileReason.HOLD
    version, revision = int(blob.generation), int(blob.metageneration)
    # The owner may be recording, so this must not take the account gate. Taking this gate checks the hold again. The
    # generation makes it an erase: without it the bucket would only hide the file.
    with storage.owner_storage_write_gate(uid, bucket):
        with legal_holds.background_erase_gate(uid), legal_holds.background_erase_request(uid):
            blob.delete(
                if_generation_match=version,
                if_metageneration_match=revision,
                timeout=legal_holds.ERASE_RPC_SECONDS,
                retry=None,
            )
    return None


def _protect(uid: str, blob: Any, hold: dict[str, Any]) -> None:
    for attempt in range(3):
        if blob.temporary_hold and carries_legal_hold(blob, uid):
            return
        prior = str(bool(blob.temporary_hold))
        blob.metadata = legal_hold_markers(uid, str(hold.get('ticket') or ''), datetime.now(timezone.utc), prior)
        blob.temporary_hold = True
        try:
            blob.patch(if_metageneration_match=blob.metageneration, timeout=RPC_SECONDS, retry=SHORT_RETRY)
            return
        except PreconditionFailed:
            if attempt == 2:
                raise
            blob.reload(timeout=RPC_SECONDS)  # `hold place` can reach the file at the same moment.
