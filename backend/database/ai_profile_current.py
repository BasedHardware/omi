"""Whether the generated AI profile may still be used: not once a conversation was deleted after it was written."""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from google.cloud.firestore_v1 import FieldFilter

from database._client import get_data_plane_firestore_client
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.firestore_retry import FIRESTORE_NO_RETRY

logger = logging.getLogger(__name__)

CHECK_SECONDS = 2.0
# A deletion is stamped just before it commits, on another server's clock.
CLOCK_MARGIN = timedelta(seconds=10)
# Records the server writes on its own: a merge keeps the words under another conversation,
# and an empty recording never had any. More than this many in a row counts as a deletion.
AUTOMATIC_FIELDS = ('sync_merged_into', 'empty_recording')
MAX_RECORDS = 50


def _written_at(profile: dict) -> Optional[datetime]:
    """When the profile's sources were read, which is before the model ran."""
    try:
        written = datetime.fromisoformat(str(profile.get('refreshed_at')).replace('Z', '+00:00'))
    except ValueError:
        return None
    return written if written.tzinfo else written.replace(tzinfo=timezone.utc)


def deleted_since(
    uid: str, since: Optional[datetime], *, client: Any = None, timeout: Optional[float] = CHECK_SECONDS
) -> bool:
    """Whether the owner deleted a conversation at or after ``since`` (``None``: ever)."""
    client = client if client is not None else get_data_plane_firestore_client()
    query = client.collection('users').document(uid).collection(TOMBSTONES)
    if since is not None:
        query = query.where(filter=FieldFilter('deleted_at', '>=', since))
    query = query.select(list(AUTOMATIC_FIELDS)).limit(MAX_RECORDS)
    records = [record.to_dict() or {} for record in query.stream(retry=FIRESTORE_NO_RETRY, timeout=timeout)]
    return len(records) == MAX_RECORDS or any(not any(map(record.get, AUTOMATIC_FIELDS)) for record in records)


def usable_profile(
    uid: str, profile: Optional[dict], *, client: Any = None, timeout: Optional[float] = CHECK_SECONDS
) -> Optional[dict]:
    """The stored profile, or ``None`` when it may hold a conversation that is deleted now.

    Every deletion commits its record first, on every server version and under a legal
    hold, so that record alone retires the profile. The deletion itself does no extra work.
    The person's own edit is their text and stays. An unreadable check means no profile.
    """
    if not profile or not profile.get('profile_text') or profile.get('source') == 'user_edit':
        return profile
    written = _written_at(profile)
    try:
        outdated = deleted_since(uid, written and written - CLOCK_MARGIN, client=client, timeout=timeout)
    except Exception as error:
        logger.warning('event=ai_profile_current outcome=unavailable exc=%s', type(error).__name__)
        return None
    return None if outdated else profile
