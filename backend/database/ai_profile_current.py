"""Whether the generated AI profile may still be used: not once a conversation was deleted after it was written."""

import logging
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any, Optional

from cachetools import LRUCache
from google.cloud.firestore_v1 import FieldFilter

from database._client import db as shared_client, get_data_plane_firestore_client, get_firestore_client
from database.conversation_effect_fence import ConversationEffectFenced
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
    'kept_by_merge',
    'empty_recording',
    'absorbed_by_refinement',
    'removed_by_backfill_rederive',
    'retired_by_repair',
    'removed_by_undo',
)
MAX_RECORDS = 200
SOURCE_BACKEND = 'backend'
SOURCE_USER_EDIT = 'user_edit'
SOURCE_EXPLORATION = 'exploration'
# The person's own text, kept next to one that was made from it.
USER_TEXT = 'user_text'
# What the Mac puts between the profile it read and new insights, and how long finding those can take.
EXPLORATION_SEPARATOR = '\n\n--- File Exploration Insights ---\n'
EXPLORATION_TAKES = timedelta(hours=1)
# How far this server has read each owner's records, so the next check reads newer ones only.
# After this long it reads them all again, in case one was stored with an old stamp.
CHECKED_FOR = timedelta(hours=1)
_checked: LRUCache = LRUCache(maxsize=20_000)
# Enough for deciding whether to ask for a new profile. Every use of the text itself checks now.
CHECKED_LATELY = timedelta(minutes=5)
_checked_lock = Lock()


class ProfileSourcesDeleted(ConversationEffectFenced):
    """A conversation was deleted after the sources of a new profile were read."""


def _time(value: Any) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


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


def _window(profile: dict) -> tuple[Optional[datetime], Optional[datetime]]:
    """From which stamp on a deletion retires this text, and since when the database must have stored it."""
    source = profile.get('source')
    read = _time(profile.get('sources_read_at')) if source in (SOURCE_BACKEND, SOURCE_EXPLORATION) else None
    if read:
        return read - STAMP_MARGIN, read
    written = _time(profile.get('refreshed_at')) if source == SOURCE_BACKEND else None
    return written and written - CLOCK_MARGIN, None


def _outdated(
    uid: str, profile: dict, *, client: Any, timeout: Optional[float], budget: Any, lately: bool = False
) -> bool:
    """``deleted_since`` for this text. What an earlier check here has read is not read again."""
    client = client if client is not None else get_data_plane_firestore_client()
    if client is shared_client:  # The same one under two names.
        client = get_firestore_client()
    since, committed = _window(profile)
    key, started = (id(client), uid, since, committed), datetime.now(timezone.utc)
    with _checked_lock:
        _, full, last, retired = _checked.get(key) or (None, None, None, False)
    if not full or started - full > CHECKED_FOR:
        full, last = started, None
    elif retired:
        return True  # A deletion is final.
    elif lately and last and started - last <= CHECKED_LATELY:
        return False
    newer = max(filter(None, (since, last and last - STAMP_MARGIN)), default=None)
    retired = deleted_since(uid, newer, committed=committed, client=client, timeout=timeout, budget=budget)
    with _checked_lock:
        _checked[key] = (client, full, started, retired)  # Holding the client keeps its id its own.
    return retired


def user_text(profile: dict) -> Optional[str]:
    """What the person wrote themselves, also while a text made from it is the stored one."""
    text = profile.get('profile_text') if profile.get('source') == SOURCE_USER_EDIT else profile.get(USER_TEXT)
    return (text.strip() or None) if isinstance(text, str) else None


def current_profile(
    uid: str,
    profile: Optional[dict],
    *,
    client: Any = None,
    timeout: Optional[float] = CHECK_SECONDS,
    budget: Any = None,
    lately: bool = False,
) -> Optional[dict]:
    """The profile to use, or ``None`` when it may hold a conversation that is deleted now. Raises if unreadable.

    Every deletion commits its record first, on every server version and under a legal
    hold, so that record alone retires the profile. The deletion itself does no extra work.
    The person's own edit is their text and stays, and it comes back when a text made from it
    is retired. Only this server knows when it read a profile's sources: a text from an app
    lasts until the first deletion. ``lately`` accepts a check of the last minutes: only for
    deciding whether a new profile is due, never for using this one.
    """
    if not profile or not profile.get('profile_text') or profile.get('source') == SOURCE_USER_EDIT:
        return profile
    try:
        outdated = _outdated(uid, profile, client=client, timeout=timeout, budget=budget, lately=lately)
    except ListReadBudgetExhausted:
        raise
    except Exception as error:
        raise ConversationMarkersUnavailable('Deletions unavailable') from error
    if not outdated:
        return {key: value for key, value in profile.items() if key != USER_TEXT}
    own = user_text(profile)
    return (
        {'profile_text': own, 'source': SOURCE_USER_EDIT, 'generated_at': profile.get('generated_at')} if own else None
    )


def require_current(uid: str, profile: dict, *, client: Any) -> None:
    """Refuse to store a text when a conversation was deleted since its sources were read.

    Not a read of the transaction that stores it: that would make a deletion wait for it. A deletion
    during the commit itself still retires the text for every reader.
    """
    since, committed = _window(profile)
    try:
        outdated = deleted_since(uid, since, committed=committed, client=client)
    except Exception as error:
        raise ConversationMarkersUnavailable('Deletions unavailable') from error
    if outdated:
        raise ProfileSourcesDeleted('a source of the profile was deleted')


def exploration_read_at(text: str, stored: dict) -> Optional[str]:
    """Since when a deletion can concern a text the Mac made from the profile it read and new insights.

    ``None`` if that is not known: the text it built on is not the stored one or the person's own.
    """
    base, separator, _ = text.rpartition(EXPLORATION_SEPARATOR)
    base = base.strip()
    at = datetime.now(timezone.utc) - EXPLORATION_TAKES
    if not separator:
        return at.isoformat()
    if not base:
        return None
    if stored.get('source') == SOURCE_USER_EDIT or not str(stored.get('profile_text') or '').strip().startswith(base):
        return at.isoformat() if (user_text(stored) or '').startswith(base) else None
    # Also right for a text that a deletion has ended: the same deletion then ends the new one.
    since, read = _window(stored)
    if not since:
        return None
    return min(at, read or since).isoformat()


def usable_profile(uid: str, profile: Optional[dict], **options: Any) -> Optional[dict]:
    """``current_profile`` for a prompt or a screen: an unreadable check means no profile."""
    try:
        return current_profile(uid, profile, **options)
    except ConversationMarkersUnavailable as error:
        logger.warning('event=ai_profile_current outcome=unavailable exc=%s', type(error.__cause__).__name__)
        return None
