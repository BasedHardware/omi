"""Chat voice messages and import archives in the temporary bucket: keep them under a legal hold, erase them otherwise.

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
    LEGAL_HOLD_PRIOR_KEY,
    OperationalStorageHoldBlocked,
    assert_no_protected_object_hold,
    carries_legal_hold,
    legal_hold_markers,
)
from utils.observability.fallback import record_fallback
from utils.observability.held_content import record_temporary_file
from utils.observability.reasons import TemporaryFileReason
from utils.other import storage  # storage.py imports this module the same way, so either may load first.

logger = logging.getLogger(__name__)

RPC_SECONDS = 5
HOLD_READ_SECONDS = 3
SHORT_RETRY = DEFAULT_RETRY.with_timeout(RPC_SECONDS)  # A person waits for the upload.
# The hold could not be read. The file outlives the outage, the 6-hourly hold job checks it, and it still goes.
UNVERIFIED_LIFE = timedelta(days=7)
RETRYABLE = (TemporaryFileReason.BUSY, TemporaryFileReason.OTHER)


def protect_if_held(uid: str, blob: Any) -> None:
    """Call after the upload. ``hold place`` writes the hold before it lists files, so a hold placed during the upload
    is either read here or finds the file."""
    try:
        if not storage.uses_real_gcs_bucket(blob.bucket):
            return
        try:
            hold = _active_hold(uid)
        except Exception:
            blob.custom_time = datetime.now(timezone.utc) + UNVERIFIED_LIFE
            blob.metadata = {'owner_check': 'pending'}
            blob.patch(timeout=RPC_SECONDS)
            _upload_unchecked(TemporaryFileReason.UNVERIFIED)
            return
        if hold and _protect(uid, blob, hold):
            record_temporary_file(TemporaryFileReason.PROTECTED)
    except Exception:
        # The delete below checks the hold again, and the 6-hourly hold job covers what both miss.
        _upload_unchecked(TemporaryFileReason.UNPROTECTED)


def _upload_unchecked(reason: TemporaryFileReason) -> None:
    record_temporary_file(reason)
    record_fallback(
        component='audio_custody',
        from_mode='hold_checked_upload',
        to_mode=f'{reason.value}_upload',
        reason='other',
        outcome='degraded',
        log=logger,
    )


def delete_temporary_file(bucket: Any, path: str, uid: str, generation: int | None) -> TemporaryFileReason | None:
    """Erase one file, or count why it stays. Never raises. A caller may retry a ``RETRYABLE`` reason."""
    try:
        kept = _delete(bucket, path, uid, generation)
    except NotFound:
        return None
    except Exception as exc:
        kept = kept_reason(exc)
        if kept is TemporaryFileReason.OTHER:
            logger.warning('temporary file cleanup deferred error_class=%s', type(exc).__name__)
    if kept:
        record_temporary_file(kept)
    return kept


def kept_reason(exc: Exception) -> TemporaryFileReason:
    """Why an erase that raised left the file."""
    if isinstance(exc, (legal_holds.LegalHoldActive, OperationalStorageHoldBlocked)):
        return TemporaryFileReason.HOLD
    if isinstance(exc, Forbidden) and _names_a_hold(exc):
        return TemporaryFileReason.HOLD
    busy = (legal_holds.DestructiveOperationInProgress, legal_holds.DestructiveGateTakeover, PreconditionFailed)
    # A failed precondition means that `hold place` or `hold release` just ran.
    return TemporaryFileReason.BUSY if isinstance(exc, busy) else TemporaryFileReason.OTHER


def _names_a_hold(exc: Forbidden) -> bool:
    """Storage says why it refused. A refusal by Firestore carries other objects here, and it is not a hold."""
    return any(isinstance(error, dict) and error.get('reason') == 'objectUnderActiveHold' for error in exc.errors)


def _delete(bucket: Any, path: str, uid: str, generation: int | None) -> TemporaryFileReason | None:
    blob = bucket.blob(path)
    if not storage.uses_real_gcs_bucket(bucket):
        blob.delete(**({'if_generation_match': generation} if generation is not None else {}))
        return None
    blob.reload(timeout=RPC_SECONDS, retry=None)
    if generation is not None and int(blob.generation) != generation:
        return None  # A newer upload owns the name.
    hold = _active_hold(uid)
    if hold and _protect(uid, blob, hold):
        return TemporaryFileReason.HOLD
    with storage.owner_storage_write_gate(uid, bucket):
        erase_version(uid, blob)
    return None


def erase_version(uid: str, blob: Any) -> None:
    """Erase the version that the caller has just reloaded, or raise."""
    # The owner may be recording, so this must not take the account gate. Taking this gate checks the hold again, and
    # `hold place` cannot run while it is taken.
    with legal_holds.background_erase_gate(uid):
        _unmark(uid, blob)
        assert_no_protected_object_hold(blob)
        if blob.temporary_hold:
            raise OperationalStorageHoldBlocked('object is held')
        legal_holds.assert_background_erase_permitted(uid)  # The request above may have used up the gate's time.
        with legal_holds.background_erase_request(uid):
            # `reload` set the generation, which makes this an erase. Without one the bucket only hides the file.
            blob.delete(
                if_generation_match=int(blob.generation),
                if_metageneration_match=int(blob.metageneration),
                timeout=legal_holds.ERASE_RPC_SECONDS,
                retry=None,
            )


def _active_hold(uid: str) -> dict[str, Any] | None:
    hold = legal_holds.read_legal_hold(uid, timeout=HOLD_READ_SECONDS)
    return hold if hold and hold.get('active') is True else None


def _protect(uid: str, blob: Any, hold: dict[str, Any]) -> bool:
    """Mark the file, or return False if the hold has just ended."""
    for attempt in range(3):
        if blob.temporary_hold and carries_legal_hold(blob, uid):
            break
        prior = str(bool(blob.temporary_hold))
        blob.metadata = legal_hold_markers(uid, str(hold.get('ticket') or ''), datetime.now(timezone.utc), prior)
        blob.temporary_hold = True
        try:
            blob.patch(if_metageneration_match=blob.metageneration, timeout=RPC_SECONDS, retry=SHORT_RETRY)
            break
        except PreconditionFailed:
            if attempt == 2:
                raise
            blob.reload(timeout=RPC_SECONDS, retry=SHORT_RETRY)  # `hold place` can reach the file at the same moment.
    if _active_hold(uid):
        return True
    # `hold release` may have listed the files before this mark, so nothing else would take it off.
    with legal_holds.background_erase_gate(uid):
        _unmark(uid, blob)
    return False


def _unmark(uid: str, blob: Any) -> None:
    """Take off the mark of a hold that ended. The caller owns the erase gate, so no new hold can count on the mark."""
    if not carries_legal_hold(blob, uid):
        return
    blob.temporary_hold = blob.metadata.get(LEGAL_HOLD_PRIOR_KEY) == 'True'
    blob.metadata = {key: None for key in LEGAL_HOLD_KEYS}
    legal_holds.assert_background_erase_permitted(uid)
    with legal_holds.background_erase_request(uid):
        blob.patch(if_metageneration_match=blob.metageneration, timeout=legal_holds.ERASE_RPC_SECONDS, retry=None)
