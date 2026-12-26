"""Stored candidate filter for the default v3 Home list, and the per-owner cutoff that makes it safe.

Every writer stamps ``home_list_visible`` (true iff neither source flag is set) on the rows it
creates or whose flags it changes. Rows that predate those writers carry no bit, so an index
query cannot serve an owner's whole history. Instead each admitted owner gets a cutoff ``T``,
certified once: the newest ``created_at`` across all of the owner's conversations, and never
earlier than the writer fence (the configured time by which every conversation writer serves
the stamping code). Every row above ``T`` was created (or moved there) by a stamping writer,
so Home serves ``created_at > T`` from the index and the rest from the legacy scan. With no
fence configured nothing is certified, and every owner stays on the legacy scan.
"""

import hashlib
import logging
import os
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from threading import Lock
from time import monotonic
from typing import Any, Mapping, Optional

from google.api_core.exceptions import AlreadyExists, Conflict
from google.cloud import firestore
from prometheus_client import REGISTRY, Counter

from database._client import get_firestore_client
from models.pre_pairing_quarantine import is_pre_pairing_quarantined

logger = logging.getLogger(__name__)

FIELD = 'home_list_visible'
FLAGS = ('recording', 'home_hidden')

# users/{uid}/home_list_index/cutoff holds {cutoff, certified_at, version}: no content, one per owner.
# Account erasure removes it with the rest of the users/{uid} subtree.
CUTOFF_COLLECTION = 'home_list_index'
CUTOFF_DOC = 'cutoff'

ENABLED_ENV = 'OMI_HOME_VISIBILITY_INDEX_ENABLED'
OWNERS_ENV = 'OMI_HOME_VISIBILITY_INDEX_OWNERS'
PERCENT_ENV = 'OMI_HOME_VISIBILITY_INDEX_PERCENT'
AUDIT_PERCENT_ENV = 'OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT'
# 'beta' also admits owners whose TestFlight app was seen (the v3 beta marker). Default off.
STAGE_ENV = 'OMI_HOME_VISIBILITY_INDEX_STAGE'
# ISO-8601 UTC time by which every conversation writer serves the stamping code. Unset: no cutoff.
WRITER_FENCE_ENV = 'OMI_HOME_VISIBILITY_INDEX_WRITERS_SERVING_AT'

# A newest row further in the future than this is a malformed ordering key, not clock skew.
_FUTURE_TOLERANCE = timedelta(minutes=5)
_REFUSAL_RETRY_SECONDS = 600
_CACHE_SIZE = 50_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _counter(name: str, doc: str, labels: tuple) -> Counter:
    # Reload-safe: a module reload in tests must reuse the registered collector.
    return getattr(REGISTRY, '_names_to_collectors', {}).get(name) or Counter(name, doc, list(labels))


CUTOFF_OUTCOMES = _counter(
    'omi_home_index_cutoff_total',
    'Home index cutoff lookups by outcome (cached, stored, certified, unfenced, refused_future, refused_malformed, error).',
    ('outcome',),
)
# A closed vocabulary, bound once with literal labels.
_CUTOFF = {
    'cached': CUTOFF_OUTCOMES.labels(outcome='cached'),
    'stored': CUTOFF_OUTCOMES.labels(outcome='stored'),
    'certified': CUTOFF_OUTCOMES.labels(outcome='certified'),
    'unfenced': CUTOFF_OUTCOMES.labels(outcome='unfenced'),
    'refused_future': CUTOFF_OUTCOMES.labels(outcome='refused_future'),
    'refused_malformed': CUTOFF_OUTCOMES.labels(outcome='refused_malformed'),
    'error': CUTOFF_OUTCOMES.labels(outcome='error'),
}
PAGES = _counter(
    'omi_home_index_pages_total',
    'Default v3 Home list pages by served arm and the branches the page read.',
    ('arm', 'branch'),
)
CURSOR_REFUSED = _counter(
    'omi_home_index_cursor_refused_total',
    'Indexed Home continuations whose cursor neither branch issued, or that expired.',
    (),
)
STORAGE_ROWS = _counter(
    'omi_home_index_storage_rows_total',
    'Conversation rows a default v3 Home page consumed, by served arm and branch.',
    ('arm', 'branch'),
)
AUDIT_ROWS = _counter(
    'omi_home_index_audit_rows_total',
    'Legacy-served visible Home rows above a certified cutoff, by whether their stored bit would serve them.',
    ('result',),
)
_AUDIT = {
    'ok': AUDIT_ROWS.labels(result='ok'),
    'missing': AUDIT_ROWS.labels(result='missing'),
    'false': AUDIT_ROWS.labels(result='false'),
}
_ARMS = {'indexed', 'legacy'}
_BRANCHES = {'recent', 'tail', 'both', 'legacy'}


def visible(row):
    return not is_pre_pairing_quarantined(row) and not any(row.get(flag) for flag in FLAGS)


def stamp(patch, current=None):
    """Set the bit on a replacement or on a patch to a transactionally read row."""
    values = (patch.get(flag, (current or {}).get(flag)) for flag in FLAGS)
    patch[FIELD] = not any(value is not firestore.DELETE_FIELD and value for value in values)
    return patch


def index_enabled() -> bool:
    """Kill switch for the indexed Home read and its audit: on unless set off."""
    return os.getenv(ENABLED_ENV, 'true').strip().lower() not in {'0', 'false', 'off', 'no'}


def _owners() -> set:
    return {value.strip() for value in os.getenv(OWNERS_ENV, '').split(',') if value.strip()}


def _percent(name: str) -> float:
    try:
        return min(100.0, max(0.0, float(os.getenv(name, '0') or 0)))
    except ValueError:
        return 0.0


def _bucket(uid: str, salt: str) -> float:
    """Stable 0-100 position of an owner, independent per cohort."""
    digest = hashlib.sha256(f'{salt}:{uid}'.encode()).digest()
    return int.from_bytes(digest[:4], 'big') / 2**32 * 100


def _testflight_owner(uid: str) -> bool:
    if os.getenv(STAGE_ENV, 'off').strip().lower() != 'beta':
        return False
    from utils.conversations import beta_client_marker

    return beta_client_marker.client_seen_cached(uid)


def writer_fence() -> Optional[datetime]:
    """The configured writer fence, or None when unset or not an aware ISO-8601 time."""
    raw = os.getenv(WRITER_FENCE_ENV, '').strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        return None
    return value if value.tzinfo is not None else None


def enabled(uid) -> bool:
    """Whether this owner's default v3 Home is served from the index above its cutoff."""
    if not uid or not index_enabled():
        return False
    return uid in _owners() or _bucket(uid, 'home-index-serve') < _percent(PERCENT_ENV) or _testflight_owner(uid)


def audit_enabled(uid) -> bool:
    """Whether a legacy-served page checks its rows' stored bits (no extra row reads)."""
    if not uid or not index_enabled():
        return False
    # Admitted owners count too: an app that does not negotiate the index still reads legacy pages.
    return _bucket(uid, 'home-index-audit') < _percent(AUDIT_PERCENT_ENV)


class _Cutoffs:
    """Process-local memo. A stored cutoff never changes, so it never goes stale."""

    def __init__(self):
        self.lock = Lock()
        self.values: 'OrderedDict[str, datetime]' = OrderedDict()
        self.refused: dict = {}

    def get(self, uid):
        with self.lock:
            value = self.values.get(uid)
            if value is not None:
                self.values.move_to_end(uid)
                return value, False
            until = self.refused.get(uid)
            if until is not None and until > monotonic():
                return None, True
            self.refused.pop(uid, None)
            return None, False

    def put(self, uid, value):
        with self.lock:
            self.values[uid] = value
            self.values.move_to_end(uid)
            while len(self.values) > _CACHE_SIZE:
                self.values.popitem(last=False)

    def refuse(self, uid):
        with self.lock:
            if len(self.refused) > _CACHE_SIZE:
                self.refused.clear()
            self.refused[uid] = monotonic() + _REFUSAL_RETRY_SECONDS

    def clear(self):
        with self.lock:
            self.values.clear()
            self.refused.clear()


_cutoffs = _Cutoffs()


def _stored(snapshot) -> Optional[datetime]:
    if not getattr(snapshot, 'exists', False):
        return None
    value = (snapshot.to_dict() or {}).get('cutoff')
    return value if isinstance(value, datetime) and value.tzinfo is not None else None


def _certify(user_ref, now: datetime) -> tuple[Optional[datetime], str]:
    """The newest ``created_at`` across every conversation, whatever its status or discard."""
    newest = None
    query = (
        user_ref.collection('conversations')
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .select(['created_at'])
        .limit(1)
    )
    for document in query.stream():
        newest = (document.to_dict() or {}).get('created_at')
        break
    else:
        # No conversation has an ordering key yet: every future row is written by a stamping writer.
        return _EPOCH, 'certified'
    # A string or other non-timestamp key sorts above every timestamp, so it is the one read here.
    # Neither branch's timestamp range would ever return that row, so the owner stays legacy.
    if not isinstance(newest, datetime) or newest.tzinfo is None:
        return None, 'refused_malformed'
    if newest > now + _FUTURE_TOLERANCE:
        return None, 'refused_future'
    return newest, 'certified'


def cutoff(uid: str, *, client: Any = None, now: Optional[datetime] = None) -> Optional[datetime]:
    """Return the owner's certified cutoff, certifying and storing it on first use.

    Before the writer fence (unset, malformed or still in the future) it returns None with no
    reads: a cutoff stored while some writer still skips the bit would hide that writer's rows.

    Costs nothing when memoized, one document read when stored, and on first use one bounded
    probe read plus one create. Two pods certifying at once keep whichever create lands first:
    any cutoff read after the writer fence is valid, and a stored one never moves, so a paging
    session's cutoff (bound into its cursor) stays the owner's cutoff. Returns None, and the
    caller serves legacy, when the newest key is malformed or in the future, or on any error.
    """
    now = now or datetime.now(timezone.utc)
    fence = writer_fence()
    if fence is None or now < fence:
        _CUTOFF['unfenced'].inc()
        return None
    value, refused = _cutoffs.get(uid)
    if value is not None:
        _CUTOFF['cached'].inc()
        return value
    if refused:
        return None
    if client is None:
        client = get_firestore_client()
    try:
        user_ref = client.collection('users').document(uid)
        ref = user_ref.collection(CUTOFF_COLLECTION).document(CUTOFF_DOC)
        value = _stored(ref.get())
        if value is not None:
            _CUTOFF['stored'].inc()
            # A cutoff stored before the fence existed is raised to it; cursors bound to the old one restart.
            value = max(value, fence)
            _cutoffs.put(uid, value)
            return value
        value, outcome = _certify(user_ref, now)
        _CUTOFF[outcome].inc()
        if value is None:
            _cutoffs.refuse(uid)
            return None
        value = max(value, fence)
        try:
            ref.create({'cutoff': value, 'certified_at': firestore.SERVER_TIMESTAMP, 'version': 1})
        except (AlreadyExists, Conflict):
            value = _stored(ref.get())
            if value is None:
                _cutoffs.refuse(uid)
                return None
            value = max(value, fence)
        _cutoffs.put(uid, value)
        return value
    except Exception as error:  # the legacy read is always correct; never fail Home over the index
        _CUTOFF['error'].inc()
        logger.warning('home_index_cutoff unavailable exception_type=%s', type(error).__name__)
        return None


def record_page(arm: str, branch: str, storage_rows: Any) -> None:
    arm = arm if arm in _ARMS else 'legacy'
    branch = branch if branch in _BRANCHES else 'legacy'
    PAGES.labels(arm=arm, branch=branch).inc()
    if isinstance(storage_rows, int) and storage_rows > 0:
        STORAGE_ROWS.labels(arm=arm, branch=branch).inc(storage_rows)


def audit(rows, cutoff_at: datetime) -> dict:
    """Count legacy-served visible rows above the cutoff whose stored bit the index would miss.

    A visible Home row has neither source flag set, so its bit must be true. A row reaching
    here without it is a writer that did not stamp: the index would hide it from Home.
    """
    counts = {'ok': 0, 'missing': 0, 'false': 0}
    for row in rows:
        created_at = row.get('created_at') if isinstance(row, Mapping) else None
        if not isinstance(created_at, datetime) or created_at.tzinfo is None or created_at <= cutoff_at:
            continue
        value = row.get(FIELD)
        result = 'ok' if value is True else ('missing' if value is None else 'false')
        counts[result] += 1
    for result, count in counts.items():
        if count:
            _AUDIT[result].inc(count)
    if counts['missing'] or counts['false']:
        logger.warning(
            'home_index_audit mismatch missing=%d false=%d ok=%d', counts['missing'], counts['false'], counts['ok']
        )
    return counts
