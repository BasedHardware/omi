"""Whether Batch, or what waits in front of it, still has sound of a recording that nobody was shown yet.

The end of hidden speech can erase a whole recording (``conversations_v3_hidden_speech.py``). A unit that waits, for the
plan's allowance for example, has no age limit, and its owner deleted nothing of it. Metadata only.
"""

import json
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database.batch_pipeline_purge import NAMESPACES
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import PROJECTION_OBLIGATION_STATES
from utils.batch_pipeline.input_retention import INPUT_AGE_DELETED_FIELD
from utils.encryption import decrypt

# Every job state (``config/batch_census.py``) but those that nothing leaves: committed, dead, partial_retired and
# provider_superseded.
WAITS = (
    'record_pending',
    'ready',
    'leased',
    'retry',
    'allowance_held',
    'result_ready',
    'vendor_held',
    'quarantined',
    'quarantine_parked',
    'privacy_blocked',
    'provider_pending',
    'provider_running',
    'record_recovery_waiting',
)
# A unit can start before the recording that it is a part of, and can be as long.
AROUND_SECONDS = 3600.0
PAGE = 100
# The states of a cap hold (``utils/sync/cap_hold.py``) that can still be released.
HELD = ('held', 'staging', 'sealing')
# A recording's row ends with its words. Its sound can go on for hours after the allowance was used up.
HELD_AFTER_SECONDS = 86400.0
HELD_PAGE = 2000


def waits(client: Any, uid: str, recordings: list[str], first: float, last: float) -> bool:
    """Sound of these recordings, or of about that time, is not shown yet. A full page counts as such sound."""
    key = privacy_owner_key(uid)
    low, high = first - AROUND_SECONDS, last + AROUND_SECONDS
    for namespace in NAMESPACES:
        jobs = client.collection(f'{namespace}_jobs').where(filter=FieldFilter('owner_key', '==', key))
        jobs = jobs.where(filter=FieldFilter('state', 'in', list(WAITS)))
        near = (
            jobs.where(filter=FieldFilter('capture_at', '>=', low))
            .where(filter=FieldFilter('capture_at', '<=', high))
            .order_by('capture_at')
            .order_by('segment_id')
        )
        own = [jobs.where(filter=FieldFilter('conversation_id', '==', recording)) for recording in recordings]
        for query in (near, *own):
            rows = [doc.to_dict() for doc in query.select([INPUT_AGE_DELETED_FIELD]).limit(PAGE).stream()]
            # A unit whose sound was deleted by its age can never be shown.
            if len(rows) >= PAGE or any(not (row or {}).get(INPUT_AGE_DELETED_FIELD) for row in rows):
                return True
        results = (
            client.collection(f'{namespace}_results')
            .where(filter=FieldFilter('owner_key', '==', key))
            .where(filter=FieldFilter('projection_state', 'in', list(PROJECTION_OBLIGATION_STATES)))
            .select(['capture_at', 'conversation_id'])
            .limit(PAGE)
        )
        rows = [doc.to_dict() or {} for doc in results.stream()]
        if len(rows) >= PAGE or any(
            row.get('conversation_id') in recordings or low <= (row.get('capture_at') or low) <= high for row in rows
        ):
            return True
    return False


def held(client: Any, uid: str, recording: str, first: float, last: float) -> bool:
    """Live sound of this recording waits for the plan's allowance and is not in Batch or Go yet.

    A release gives it to this recording, and is refused when that is erased. Only the encrypted metadata of a hold
    names its recording. A hold that cannot be read, and a full page, count as such sound.
    """
    holds = (
        client.collection('users')
        .document(uid)
        .collection('stt_cap_holds')
        .where(filter=FieldFilter('state', 'in', list(HELD)))
        .where(filter=FieldFilter('listed_at', '>=', first - AROUND_SECONDS))
        .where(filter=FieldFilter('listed_at', '<=', last + HELD_AFTER_SECONDS))
        .order_by('listed_at', direction=firestore.Query.DESCENDING)
        .select(['metadata'])
        .limit(HELD_PAGE)
    )
    seen = 0
    for seen, doc in enumerate(holds.stream(), 1):
        try:
            metadata = json.loads(decrypt((doc.to_dict() or {})['metadata'], uid))
            if metadata.get('target_conversation_id') == recording:
                return True
        except (AttributeError, KeyError, TypeError, ValueError):
            return True
    return seen >= HELD_PAGE
