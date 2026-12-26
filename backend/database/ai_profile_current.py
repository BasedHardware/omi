"""Whether the generated AI profile may still be used: not once a conversation was deleted after it was written."""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from google.cloud.firestore_v1 import FieldFilter

from database._client import get_data_plane_firestore_client
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.other.list_budget import ListReadBudgetExhausted

logger = logging.getLogger(__name__)

CHECK_SECONDS = 2.0
# A deletion is stamped just before it commits, on another server's clock.
CLOCK_MARGIN = timedelta(seconds=10)
# With the database's own time of commit the stamp only narrows the query, so it can be far off.
STAMP_MARGIN = timedelta(minutes=10)
# Records the server writes on its own: a merge keeps the words under another conversation,
# and an empty recording never had any. More than this many in a row counts as a deletion.
AUTOMATIC_FIELDS = (
    'sync_merged_into',
    'empty_recording',
    'absorbed_by_refinement',
    'removed_by_backfill_rederive',
    'retired_by_repair',
    'removed_by_undo',
)
MAX_RECORDS = 200
SOURCE_BACKEND = 'backend'
SOURCE_USER_EDIT = 'user_edit'


def _time(value: Any) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def sources_read_from(uid: str, *, client: Any = None) -> Optional[str]:
    """The database's clock, read before a profile's sources: a deletion that commits later was not seen."""
    client = client if client is not None else get_data_plane_firestore_client()
    snapshot = client.collection('users').document(uid).get(field_paths=['ai_user_profile.refreshed_at'])
    at = getattr(snapshot, 'read_time', None)
    return at.isoformat() if isinstance(at, datetime) else None


def deleted_since(
    uid: str,
    since: Optional[datetime],
    *,
    committed: Optional[datetime] = None,
    client: Any = None,
    timeout: Optional[float] = CHECK_SECONDS,
    budget: Any = None,
) -> bool:
    """Whether the owner deleted a conversation at or after ``since`` (``None``: ever).

    ``committed`` leaves out the records the database had stored before that time.
    """
    client = client if client is not None else get_data_plane_firestore_client()
    query = client.collection('users').document(uid).collection(TOMBSTONES)
    if since is not None:
        query = query.where(filter=FieldFilter('deleted_at', '>=', since))
    query = query.select(list(AUTOMATIC_FIELDS)).limit(MAX_RECORDS)
    read = 0
    try:
        for snapshot in query.stream(retry=FIRESTORE_NO_RETRY, timeout=timeout):
            read += 1
            if committed is not None and snapshot.create_time < committed:
                continue
            record = snapshot.to_dict() or {}
            if not any(map(record.get, AUTOMATIC_FIELDS)):
                return True
        return read == MAX_RECORDS
    finally:
        if budget is not None:
            budget.charge(max(1, read))


def current_profile(
    uid: str,
    profile: Optional[dict],
    *,
    client: Any = None,
    timeout: Optional[float] = CHECK_SECONDS,
    budget: Any = None,
) -> Optional[dict]:
    """The stored profile, or ``None`` when it may hold a conversation that is deleted now. Raises if unreadable.

    Every deletion commits its record first, on every server version and under a legal
    hold, so that record alone retires the profile. The deletion itself does no extra work.
    The person's own edit is their text and stays. Only this server knows when it read a
    profile's sources: a text from an app lasts until the first deletion.
    """
    if not profile or not profile.get('profile_text') or profile.get('source') == SOURCE_USER_EDIT:
        return profile
    ours = profile.get('source') == SOURCE_BACKEND
    read, written = (_time(profile.get(key)) if ours else None for key in ('sources_read_at', 'refreshed_at'))
    since = read - STAMP_MARGIN if read else written and written - CLOCK_MARGIN
    try:
        outdated = deleted_since(uid, since, committed=read, client=client, timeout=timeout, budget=budget)
    except ListReadBudgetExhausted:
        raise
    except Exception as error:
        raise ConversationMarkersUnavailable('Deletions unavailable') from error
    return None if outdated else profile


def usable_profile(uid: str, profile: Optional[dict], **options: Any) -> Optional[dict]:
    """``current_profile`` for a prompt or a screen: an unreadable check means no profile."""
    try:
        return current_profile(uid, profile, **options)
    except ConversationMarkersUnavailable as error:
        logger.warning('event=ai_profile_current outcome=unavailable exc=%s', type(error.__cause__).__name__)
        return None
