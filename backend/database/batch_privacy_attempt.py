"""Bounded authorization decisions owned by one task attempt, never a process."""

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import inspect
from dataclasses import dataclass, field
from threading import Lock, RLock
from datetime import datetime
import re
from typing import Any

from config.firestore_read_levers import lever_percent
from database.batch_account_authority_schema import PRIVACY_COLLECTION

TOKEN_FIELD = 'memo_token'
SCHEMA_FIELD = 'memo_schema'
TOKEN_SCHEMA = 1
# Shared with the sync writer: unchanged authority fields must not become writes.
CONVERSATION_AUTHORITY_FIELDS = frozenset(
    {'deleted', 'sync_merged_into', 'record_lane_owner', 'uses_custom_stt', 'private_cloud_sync_enabled'}
)


def omit_unchanged_conversation_authority(payload: dict, current: dict) -> None:
    """Avoid rotating the memo when a transactional update leaves authority intact.

    The current row must be read in the same transaction. Missing fields remain
    in the payload because an explicit setting can change the privacy decision.
    """
    for field in CONVERSATION_AUTHORITY_FIELDS:
        if field in payload and field in current and payload[field] == current[field]:
            del payload[field]


def token_version(snapshot):
    """Missing schema, malformed tokens or unknown server revisions never certify reuse."""
    privacy = snapshot.to_dict() or {}
    token = privacy.get(TOKEN_FIELD)
    revision = getattr(snapshot, 'update_time', None)
    if not (
        snapshot.exists
        and isinstance(revision, datetime)
        and revision.tzinfo is not None
        and revision.utcoffset() is not None
        and type(privacy.get(SCHEMA_FIELD)) is int
        and privacy[SCHEMA_FIELD] == TOKEN_SCHEMA
        and isinstance(token, str)
        and re.fullmatch('[0-9a-f]{32}', token) is not None
        and not any(privacy.get(field) for field in ('blocked', 'purging', 'memo_blocked'))
    ):
        return None
    return (token, revision.isoformat(), getattr(revision, 'nanosecond', 0))


@dataclass
class _TokenRead:
    lock: Lock = field(default_factory=Lock)
    reference: Any = None
    snapshot: Any = None
    closed: bool = False

    def clear(self, *, close=False):
        with self.lock:
            self.reference = self.snapshot = None
            self.closed |= close


_DISCLOSURE_TOKEN: ContextVar[_TokenRead | None] = ContextVar('disclosure_request_token', default=None)


@contextmanager
def disclosure_token_scope():
    """Hand a nontransactional authority read to one disclosure in this request or attempt."""
    if not (lever_percent('disclosure_memo') or lever_percent('disclosure_memo_shadow')):
        yield
        return
    # Nested attempts start fresh. Do not resume a pre-attempt certificate on exit.
    forget_disclosure_token()
    holder = _TokenRead()
    scope = _DISCLOSURE_TOKEN.set(holder)
    try:
        yield
    finally:
        holder.clear(close=True)
        try:
            _DISCLOSURE_TOKEN.reset(scope)
        except ValueError:
            # FastAPI can close a streaming dependency in another context.
            pass


def offer_disclosure_token(reference, snapshot):
    holder = _DISCLOSURE_TOKEN.get()
    if holder is None or getattr(getattr(reference, 'parent', None), 'id', None) != PRIVACY_COLLECTION:
        return
    with holder.lock:
        if not holder.closed:
            holder.reference, holder.snapshot = reference, snapshot


def take_disclosure_token(reference):
    holder = _DISCLOSURE_TOKEN.get()
    if holder is not None:
        with holder.lock:
            if holder.reference == reference and holder.reference._client is reference._client:
                snapshot = holder.snapshot
                holder.reference = holder.snapshot = None
                return snapshot
    return None


def forget_disclosure_token():
    holder = _DISCLOSURE_TOKEN.get()
    if holder is not None:
        holder.clear()


class PrivacyAttempt:
    def __init__(self):
        self._entries = OrderedDict()
        # Owner-level decisions (lever bpp_owner_memo): one entry per owner per
        # attempt, carrying the certified conversation-id union. Separate from
        # the id-set entries so every existing consumer keeps its keying.
        self._owners = OrderedDict()
        self._lock = RLock()
        self._closed = False

    def get(self, key, token):
        with self._lock:
            entry = self._entries.get(key)
            return entry[1] if not self._closed and entry is not None and entry[0] == token else None

    def forget(self, key):
        with self._lock:
            self._entries.pop(key, None)

    def put(self, key, token, generation):
        with self._lock:
            if self._closed:
                return
            self._entries[key] = (token, generation)
            self._entries.move_to_end(key)
            while len(self._entries) > 1024:
                self._entries.popitem(last=False)

    def owner_get(self, key):
        """The owner's decision entry, or None; certified per use by the caller."""
        with self._lock:
            return None if self._closed else self._owners.get(key)

    def owner_put(self, key, entry):
        with self._lock:
            if self._closed:
                return
            self._owners[key] = entry
            self._owners.move_to_end(key)
            while len(self._owners) > 1024:
                self._owners.popitem(last=False)

    def owner_forget(self, key):
        with self._lock:
            self._owners.pop(key, None)

    def reset(self):
        with self._lock:
            self._entries.clear()
            self._owners.clear()

    def close(self):
        with self._lock:
            self._closed = True
            self._entries.clear()
            self._owners.clear()


_ATTEMPT: ContextVar[PrivacyAttempt | None] = ContextVar('batch_privacy_attempt', default=None)


def current_attempt():
    return _ATTEMPT.get()


@contextmanager
def batch_privacy_attempt():
    """Always start fresh, including nested job retries and reused executor threads.

    run_blocking propagates contextvars. Closing also disables late executor
    leaves that outlive cancellation of their owning async attempt.
    """
    attempt = PrivacyAttempt()
    token = _ATTEMPT.set(attempt)
    try:
        with disclosure_token_scope():
            yield attempt
    finally:
        attempt.close()
        _ATTEMPT.reset(token)


@contextmanager
def scoped_privacy_attempt(lever_key: str):
    """Open a fresh attempt for one store call when none is current (lever bpp_attempt_scope).

    The attempt memo only certifies reuse with the memo token read inside the
    authorizing transaction, so an authority write (revoke/delete/purge) between two
    decisions in this scope rotates the token and the next decision walks live. An
    outer attempt, when present, is reused unchanged. Lever off: no-op.
    """
    if current_attempt() is not None:
        yield
        return
    from config.firestore_read_levers import lever_enabled

    if not lever_enabled('bpp_attempt_scope', lever_key):
        yield
        return
    with batch_privacy_attempt():
        yield


def with_batch_privacy_attempt(function):
    if inspect.iscoroutinefunction(function):

        @wraps(function)
        async def async_wrapped(*args, **kwargs):
            with batch_privacy_attempt():
                return await function(*args, **kwargs)

        return async_wrapped

    else:

        @wraps(function)
        def wrapped(*args, **kwargs):
            with batch_privacy_attempt():
                return function(*args, **kwargs)

    return wrapped


# This holds raw snapshots, including NOT_FOUND, never authorization decisions.
# The batch store creates a new scope inside each SDK callback, after a retry has
# opened a new transaction. References must belong to the same customer client.
_TRANSACTION_READS: ContextVar[tuple[Any, Any, dict[str, Any]] | None] = ContextVar(
    'batch_transaction_reads', default=None
)
_TRANSACTION_READ_LIMIT = 512


@contextmanager
def batch_transaction_reads(client, transaction):
    token = _TRANSACTION_READS.set((client, transaction, {}))
    try:
        yield
    finally:
        _TRANSACTION_READS.reset(token)


def transaction_snapshot(reference, transaction, read):
    scope = _TRANSACTION_READS.get()
    if scope is None or transaction is not scope[1] or getattr(reference, '_client', None) is not scope[0]:
        return read()
    # Never bypass the SDK's read-after-write check if an existing caller has
    # written directly to the raw transaction instead of staging via the store.
    if not getattr(transaction, 'in_progress', True) or getattr(transaction, '_write_pbs', ()):
        return read()
    snapshots = scope[2]
    path = reference.path
    # Authority tokens and account deletion markers must be read afresh on each
    # check. In particular, certificate acceptance times the actual token RPC.
    if not path.startswith('users/'):
        return read()
    if path in snapshots:
        return snapshots[path]
    snapshot = read()
    if len(snapshots) < _TRANSACTION_READ_LIMIT:
        snapshots[path] = snapshot
    return snapshot
