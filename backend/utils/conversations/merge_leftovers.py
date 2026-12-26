"""Remove the copies a stopped merge made under its merged ID, once nothing can use them.

A merge copies its sources' sound before it saves the merged recording. If it stops in between, the originals come
back and the copies stay under an ID that never became a recording. Deletion and a data export start from a
recording, so neither finds them. The merge job does: it made the ID and knows that it never committed.
"""

from datetime import timedelta
from enum import StrEnum
import logging
import os
from typing import Any

from google.api_core.exceptions import NotFound, PreconditionFailed
from prometheus_client import Counter

from config.merge_leftovers import enabled
from config.record_wal_storage import canonical_regional_bucket
from database import conversation_merge_jobs as store, legal_holds
from database.account_deletion_operational_holds import OperationalStorageHoldBlocked, assert_no_protected_object_hold
from utils.conversations.merge_carried_audio import RETRY
from utils.observability.reasons import ReasonFamily, reason_label
from utils.other import storage

logger = logging.getLogger(__name__)

# What a merge copies, and what playback builds from it once the merged row is saved.
PREFIXES = ('chunks', 'raw-live', 'audio-outbox', 'audio', 'merged', 'playback')
# One sweep handles many jobs. A larger recording takes several of them.
MAX_DELETES = 200
SOON, DAILY = timedelta(minutes=10), timedelta(days=1)
MAX_FAILURES = 5


class LeftoverOutcome(StrEnum):
    UNKNOWN = 'unknown'
    REMOVED = 'removed'
    KEPT_OLDER = 'kept_older'  # Stored before the job was admitted.
    KEPT_REFERENCED = 'kept_referenced'
    KEPT_CHANGED = 'kept_changed'
    FAILED = 'failed'


OBJECTS = Counter('omi_conversation_merge_leftover_objects_total', 'Copies left by stopped merges', ['outcome'])
OBJECTS.labels(outcome=LeftoverOutcome.FAILED)  # Starts at 0, so that the first failure counts as an increase.


def _count(outcome: LeftoverOutcome, objects: int = 1) -> None:
    OBJECTS.labels(outcome=reason_label(ReasonFamily.WORK_OUTCOME, outcome, LeftoverOutcome)).inc(objects)


def clean(job_id: str, *, firestore_client: Any = None) -> str:
    """Run one due cleanup. The job stays owed until every copy is gone or belongs to a recording."""
    job = store.claim_leftovers(job_id, firestore_client=firestore_client)
    if job is None:
        return 'not_due'
    failed = False
    try:
        if job['account_pending_deletion']:  # The wipe deletes the copies and this job.
            result, retry_in = 'account_pending_deletion', DAILY
        elif not enabled():
            result, retry_in = 'disabled', DAILY
        else:
            result, retry_in = _clean(job, firestore_client)
    except (legal_holds.LegalHoldActive, OperationalStorageHoldBlocked):
        result, retry_in = 'held', DAILY
    except (legal_holds.DestructiveOperationInProgress, legal_holds.DestructiveGateTakeover):
        result, retry_in = 'busy', SOON
    except Exception as error:
        _count(LeftoverOutcome.FAILED)
        logger.warning('event=conversation_merge_leftovers outcome=failed exception_type=%s', type(error).__name__)
        failed = True
        result, retry_in = 'failed', DAILY if job.get('leftovers_failures', 0) + 1 >= MAX_FAILURES else SOON
    store.settle_leftovers(job, retry_in=retry_in, failed=failed, firestore_client=firestore_client)
    return result


def _clean(job: dict, firestore_client: Any) -> tuple[str, timedelta | None]:
    uid, target = job['uid'], job['merge_target_id']
    if not all(isinstance(part, str) and part and '/' not in part for part in (uid, target)):
        raise ValueError('merge job has no valid merged ID')
    # Listed first, checked second: whoever else stores sound under this ID says so before it stores any.
    copies = listed(uid, target)
    if not copies:
        return 'done', None
    if named_by := store.leftovers_named_by(job, firestore_client=firestore_client):
        _count(LeftoverOutcome.KEPT_REFERENCED, len(copies))
        return 'referenced', None if named_by == 'row' else DAILY
    ours = [blob for blob in copies if blob.time_created and blob.time_created >= job['created_at']]
    if len(ours) < len(copies):
        _count(LeftoverOutcome.KEPT_OLDER, len(copies) - len(ours))
    changed = False
    if ours:
        # The owner may be recording, so this must not take the account gate, which refuses live sound.
        with legal_holds.background_erase_gate(uid, firestore_client=firestore_client):
            for blob in ours[:MAX_DELETES]:
                assert_no_protected_object_hold(blob)
                if getattr(blob, 'temporary_hold', None):
                    raise OperationalStorageHoldBlocked('held audio is protected')
                legal_holds.assert_background_erase_permitted(uid)
                changed = not _delete(uid, blob) or changed
    if changed or len(ours) > MAX_DELETES:
        return 'partly', SOON
    return 'done', None


def listed(uid: str, target: str) -> list[Any]:
    names = {
        storage.private_cloud_sync_bucket,
        os.getenv('BUCKET_AUDIO_DERIVED', '').strip(),
        canonical_regional_bucket(),
    }
    copies = []
    for bucket in (storage._get_storage_client().bucket(name) for name in sorted(filter(None, names))):
        versions = {'versions': True} if storage.uses_real_gcs_bucket(bucket) else {}
        for prefix in PREFIXES:
            copies += bucket.list_blobs(prefix=f'{prefix}/{uid}/{target}/', timeout=30, retry=RETRY, **versions)
    return copies


def _delete(uid: str, blob: Any) -> bool:
    """Delete exactly the listed version. False if it changed since."""
    try:
        with legal_holds.background_erase_request(uid):
            blob.delete(
                if_generation_match=blob.generation,
                if_metageneration_match=blob.metageneration,
                timeout=legal_holds.ERASE_RPC_SECONDS,
                retry=None,
            )
    except NotFound:
        return True  # An earlier attempt deleted it and lost the reply.
    except PreconditionFailed:
        _count(LeftoverOutcome.KEPT_CHANGED)
        return False
    _count(LeftoverOutcome.REMOVED)
    return True
