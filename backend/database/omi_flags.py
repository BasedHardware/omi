"""Omi feature-flag store backed by a dedicated Firestore database.

The flag writer owns writes to the store configured by ``OMI_FLAGS_FIRESTORE_PROJECT``
and ``OMI_FLAGS_FIRESTORE_DATABASE``. The production project requires a named database.
Unset project means the store is unconfigured and
every reader falls back to its previous source. Runtime docs:
``backend/docs/runbooks/omi-flags.md``.

Layout:
- ``omi_flags/{key}``: one runtime rule per flag (see ``utils.omi_flags.FlagRule``).
- ``omi_flags_meta/state``: ``{version}``, bumped by every write; readers poll it.
- ``omi_flags_audit/{auto}``: append-only change log written in the same transaction.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config.refused_flag_rules import refuse_rule
from database.redis_connection import create_bounded_redis_client
from utils.staging_fence import PROD_FIRESTORE_PROJECT

FLAGS_COLLECTION = 'omi_flags'
META_COLLECTION = 'omi_flags_meta'
META_DOC = 'state'
AUDIT_COLLECTION = 'omi_flags_audit'
REDIS_VERSION_KEY = 'omi_flags:version'
# Serving reads are bounded: a slow store must not stall the request that triggered the refresh.
READ_TIMEOUT_SECONDS = 3.0
REDIS_TIMEOUT_SECONDS = 0.25
FLAG_PLATFORMS = ('ios', 'android')


class InvalidFlagPlatformsError(ValueError):
    """The stored or proposed platform list cannot be evaluated."""


def parse_platforms(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or any(platform not in FLAG_PLATFORMS for platform in value):
        raise InvalidFlagPlatformsError('platforms must be a list containing only ios or android')
    return tuple(value)


def store_target() -> tuple[str, str] | None:
    """(project, database) of the flag store, or None when unconfigured. Read at call time."""
    project = os.getenv('OMI_FLAGS_FIRESTORE_PROJECT', '').strip()
    if not project:
        return None
    database = os.getenv('OMI_FLAGS_FIRESTORE_DATABASE', '').strip() or '(default)'
    return project, database


@lru_cache(maxsize=4)
def _client_for(project: str, database: str) -> Any:
    if project == PROD_FIRESTORE_PROJECT and database == '(default)':
        raise RuntimeError('OMI_FLAGS_FIRESTORE_DATABASE must name a database such as omi-flags in based-hardware')
    # Runtime identity (ADC): the flag project grants read to the serving SAs and write only to the writer.
    return firestore.Client(project=project, database=database)


def flags_client() -> Any | None:
    target = store_target()
    return _client_for(*target) if target else None


def read_version(client: Any) -> int:
    snap = client.collection(META_COLLECTION).document(META_DOC).get(timeout=READ_TIMEOUT_SECONDS)
    return _snapshot_version(snap)


def read_all(client: Any) -> tuple[int, dict[str, dict[str, Any]]]:
    """Version first, then rules: a write racing the read is picked up by the next version poll."""
    version = read_version(client)
    rules = {
        doc.id: doc.to_dict() or {} for doc in client.collection(FLAGS_COLLECTION).stream(timeout=READ_TIMEOUT_SECONDS)
    }
    return version, rules


@lru_cache(maxsize=1)
def _redis() -> Any:
    # Bounded sockets: a blackholed Redis must not hang the refresh that holds the snapshot lock.
    return create_bounded_redis_client(REDIS_TIMEOUT_SECONDS)


def read_redis_version() -> int | None:
    """Fast-path change signal. None on a miss or any Redis error (the Firestore poll still runs)."""
    try:
        raw = _redis().get(REDIS_VERSION_KEY)
    except Exception:
        return None
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def publish_redis_version(version: int) -> bool:
    try:
        _redis().set(REDIS_VERSION_KEY, str(version))
        return True
    except Exception:
        return False


def read_audit(client: Any, key: str, limit: int = 20) -> list[dict[str, Any]]:
    rows = [
        doc.to_dict() or {}
        for doc in client.collection(AUDIT_COLLECTION).where(filter=FieldFilter('key', '==', key)).stream()
    ]
    rows.sort(key=lambda row: row.get('version') or 0, reverse=True)
    return rows[:limit]


class StaleRuleError(RuntimeError):
    """The stored rule changed after the caller read it; nothing was written."""


_UNCHECKED: Any = object()


def _rule_identity(rule: dict[str, Any] | None) -> tuple[bool, Any]:
    # Every write_rule write stamps the global version; a rule written another way is compared whole.
    if rule is None:
        return (False, None)
    version = rule.get('version')
    return (True, ('version', version) if version is not None else ('rule', rule))


@dataclass(frozen=True)
class RuleWritePlan:
    before: dict[str, Any] | None
    previous_version: int
    writes: tuple[tuple[Any, dict[str, Any] | None], ...]

    @property
    def version(self) -> int:
        return self.previous_version + 1


def _snapshot_version(snapshot: Any) -> int:
    data = snapshot.to_dict() if snapshot.exists else None
    return int((data or {}).get('version') or 0)


def plan_rule_write(
    client: Any,
    key: str,
    rule: dict[str, Any] | None,
    *,
    actor: str,
    reason: str,
    expected: dict[str, Any] | None,
    transaction: Any = None,
) -> RuleWritePlan:
    """Read the current state and build the writes without queuing them."""
    meta_ref = client.collection(META_COLLECTION).document(META_DOC)
    flag_ref = client.collection(FLAGS_COLLECTION).document(key)
    audit_ref = client.collection(AUDIT_COLLECTION).document()
    if transaction is None:
        meta = meta_ref.get(timeout=READ_TIMEOUT_SECONDS)
        current = flag_ref.get(timeout=READ_TIMEOUT_SECONDS)
    else:
        meta = meta_ref.get(transaction=transaction)
        current = flag_ref.get(transaction=transaction)
    previous_version = _snapshot_version(meta)
    # Every flag write bumps the global version atomically. Without a
    # transaction, bracket the flag read to verify a consistent snapshot.
    if transaction is None and previous_version != read_version(client):
        raise StaleRuleError(key)
    before = current.to_dict() if current.exists else None
    if expected is not _UNCHECKED and _rule_identity(before) != _rule_identity(expected):
        raise StaleRuleError(key)
    version = previous_version + 1
    now = datetime.now(timezone.utc)
    after = None if rule is None else {**rule, 'key': key, 'version': version, 'updated_at': now, 'updated_by': actor}
    audit = {
        'key': key,
        'version': version,
        'actor': actor,
        'reason': reason,
        'at': now,
        'before': before,
        'after': after,
    }
    return RuleWritePlan(
        before,
        previous_version,
        ((flag_ref, after), (meta_ref, {'version': version, 'updated_at': now}), (audit_ref, audit)),
    )


def write_rule(
    client: Any,
    key: str,
    rule: dict[str, Any] | None,
    *,
    actor: str,
    reason: str,
    expected: dict[str, Any] | None = _UNCHECKED,
) -> int:
    """Replace (or delete, when ``rule`` is None) one flag, bump the version and audit it atomically.

    ``expected`` is the rule the caller read (None when absent). When given, the write is refused with
    StaleRuleError if the stored rule has since changed, so a decision made on that snapshot cannot
    overwrite a concurrent write. A rule for a key in ``config.refused_flag_rules`` is refused; deleting one is not.
    """
    if rule is not None:
        refuse_rule(key)
        parse_platforms(rule.get('platforms', ()))

    @firestore.transactional
    def apply(transaction: Any) -> int:
        plan = plan_rule_write(
            client, key, rule, actor=actor, reason=reason, expected=expected, transaction=transaction
        )
        for ref, fields in plan.writes:
            if fields is None:
                transaction.delete(ref)
            else:
                transaction.set(ref, fields)
        return plan.version

    return apply(client.transaction())
