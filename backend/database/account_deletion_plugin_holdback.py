"""Fail-closed holdback lists for creator-owned ``plugins_data`` records during account deletion.

During an active security or legal investigation, creator-owned ``plugins_data`` document IDs
(apps and personas) may be preserved across account deletion from two server-owned sources on
the customer data plane:

1. **Global restricted store (primary source of truth for incident-wide holds):**
   ``account_deletion_plugin_holdbacks/_manifest`` + 16 deterministic hash-prefix shards
   (``shard_0``..``shard_f``), verified on every read for schema, exact count, and SHA-256
   checksums. Record IDs never sit in source code or logs.
2. **Per-account marker override:**
   ``account_deletions/{uid}.preserve_plugin_app_ids`` for case-specific additive holds.

**Conflict / precedence policy (Union):**
When both sources are present, account deletion preserves their **union**
(``marker_ids | global_matched_ids``). Neither source can silently weaken the other; removing a
record ID from the global store makes it deletable unless explicitly pinned on the account's
marker (and vice versa).

**Scoped fail-closed behavior:**
- Any missing/unreadable/malformed deletion marker fails closed before any deletion and emits
  ``event=account_deletion_plugin_holdback_unavailable`` (so missing-marker stops are counted
  and alerted even though no marker row is written).
- An account that owns zero ``plugins_data`` documents cannot match the global list and is not
  delayed by a global store outage.
- An account that owns one or more ``plugins_data`` documents MUST verify the global holdback
  store (``_manifest`` + all 16 shards, counts, per-shard SHA-256, and global ``ids_sha256``);
  any missing document, read error, count mismatch, or SHA-256 checksum mismatch fails closed
  before any deletion and emits ``event=account_deletion_plugin_holdback_unavailable``.
- The periodic deletion monitor also runs a full-store verification (``_manifest`` + all 16
  shards + global SHA-256) every <1h so a store outage alerts even at zero deletion traffic.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import logging
import re
from typing import Any, cast

from google.cloud import firestore

from database._client import run_transactional
from database.account_deletion_creator_apps import creator_owned_app_ids
from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key

logger = logging.getLogger(__name__)

PRESERVE_PLUGIN_APP_IDS_FIELD = 'preserve_plugin_app_ids'
PLUGIN_HOLDBACK_COLLECTION = 'account_deletion_plugin_holdbacks'
PLUGIN_HOLDBACK_MANIFEST_DOC_ID = '_manifest'
PLUGIN_HOLDBACK_SCHEMA_VERSION = 1
PLUGIN_HOLDBACK_SHARD_STRATEGY = 'sha256_hex_1'
PLUGIN_HOLDBACK_SHARD_KEYS: tuple[str, ...] = tuple('0123456789abcdef')
PLUGIN_HOLDBACK_UNAVAILABLE_EVENT = 'account_deletion_plugin_holdback_unavailable'

_HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
_LABEL_SLUG_RE = re.compile(r'^[a-z0-9_]+$')


class PluginHoldbackReadError(RuntimeError):
    """A plugin holdback list (per-marker or global store) could not be read or validated."""

    def __init__(self, message: str, *, reason: str = 'holdback_unavailable') -> None:
        super().__init__(message)
        self.reason = reason if _LABEL_SLUG_RE.match(reason) else 'holdback_unavailable'


class PluginHoldbackMarkerMissingError(PluginHoldbackReadError):
    """``account_deletions/{uid}`` is absent when an authoritative deletion marker is required."""

    def __init__(self, message: str = 'account deletion marker is missing') -> None:
        super().__init__(message, reason='marker_missing')


@dataclass(frozen=True)
class GlobalPluginHoldbackVerification:
    """Aggregate verification summary of the global holdback store (zero raw IDs)."""

    total_count: int
    ids_sha256: str
    shard_counts: dict[str, int]


@dataclass(frozen=True)
class GlobalPluginHoldbackRemovalResult:
    """Aggregate summary of an atomic removal from the global holdback store (zero raw IDs)."""

    before_count: int
    removed_count: int
    not_found_count: int
    after_count: int
    ids_sha256: str


def _is_valid_firestore_doc_id(value: object) -> bool:
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    if value in {'.', '..'} or '/' in value or '\x00' in value:
        return False
    if value.startswith('__') and value.endswith('__'):
        return False
    return not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _is_non_negative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_valid_sha256_hex(value: object) -> bool:
    return isinstance(value, str) and bool(_HEX64_RE.match(value))


def plugin_holdback_shard_key(record_id: str) -> str:
    """Deterministic 1-hex-digit shard key (``'0'``..``'f'``) for a ``plugins_data`` doc ID."""
    if not _is_valid_firestore_doc_id(record_id):
        raise PluginHoldbackReadError('record_id must be a valid Firestore document id', reason='shard_invalid')
    return hashlib.sha256(record_id.encode('utf-8')).hexdigest()[0]


def plugin_holdback_shard_doc_id(shard_key: str) -> str:
    if shard_key not in PLUGIN_HOLDBACK_SHARD_KEYS:
        raise PluginHoldbackReadError('invalid plugin holdback shard key', reason='shard_invalid')
    return f'shard_{shard_key}'


def compute_plugin_holdback_ids_sha256(record_ids: Iterable[str]) -> str:
    """Canonical SHA-256 over sorted newline-joined record IDs (empty set hashes empty bytes)."""
    ordered = sorted(record_ids)
    payload = '\n'.join(ordered).encode('utf-8')
    return hashlib.sha256(payload).hexdigest()


def log_plugin_holdback_unavailable(
    *,
    reason: str,
    source: str,
    uid: str | None = None,
    error_type: str | None = None,
) -> None:
    """Emit the structured alert log for any holdback outage or missing-marker stop (zero raw IDs)."""
    safe_reason = reason if _LABEL_SLUG_RE.match(reason) else 'holdback_unavailable'
    safe_source = source if _LABEL_SLUG_RE.match(source) else 'unknown'
    owner_hash = privacy_owner_key(uid)[:12] if isinstance(uid, str) and uid.strip() else 'none'
    safe_error_type = error_type if isinstance(error_type, str) and _LABEL_SLUG_RE.match(error_type.lower()) else 'none'
    logger.error(
        'event=%s reason=%s source=%s owner_hash=%s error_type=%s',
        PLUGIN_HOLDBACK_UNAVAILABLE_EVENT,
        safe_reason,
        safe_source,
        owner_hash,
        safe_error_type,
    )


def validate_preserved_plugin_app_ids(
    raw_ids: object,
    *,
    stored: bool = False,
    error_reason: str = 'marker_invalid',
) -> frozenset[str]:
    """Strictly validate a sequence/set of creator app IDs to preserve.

    Rejects bare strings, mappings, ``None``, non-string elements, empty or whitespace-padded
    IDs, control characters, path separators, and Firestore-reserved document IDs so a
    misconfigured holdback value fails closed instead of silently erasing preserved records.
    """
    if stored:
        if not isinstance(raw_ids, list):
            raise PluginHoldbackReadError(
                f'{PRESERVE_PLUGIN_APP_IDS_FIELD} must be a list of app ids',
                reason=error_reason,
            )
        items: list[object] = cast(list[object], raw_ids)
    else:
        if not isinstance(raw_ids, (list, tuple, set, frozenset)):
            raise PluginHoldbackReadError(
                f'{PRESERVE_PLUGIN_APP_IDS_FIELD} must be a collection of app ids',
                reason=error_reason,
            )
        items = list(cast(list[object] | tuple[object, ...] | set[object] | frozenset[object], raw_ids))

    validated: set[str] = set()
    for item in items:
        if not _is_valid_firestore_doc_id(item):
            raise PluginHoldbackReadError(
                f'{PRESERVE_PLUGIN_APP_IDS_FIELD} contains an invalid app id',
                reason=error_reason,
            )
        assert isinstance(item, str)
        validated.add(item)
    return frozenset(validated)


def read_preserved_plugin_app_ids(
    uid: str,
    *,
    firestore_client: Any | None = None,
    require_marker: bool = False,
) -> frozenset[str]:
    """Read and validate held-back creator app IDs from ``account_deletions/{uid}``.

    Fails closed: any read error, unreadable snapshot, malformed marker payload, explicit
    ``None`` field, or invalid ``preserve_plugin_app_ids`` value raises
    ``PluginHoldbackReadError``. When ``require_marker`` is True, an absent marker document
    raises ``PluginHoldbackMarkerMissingError``.
    """
    if not uid or not uid.strip():
        raise PluginHoldbackReadError('uid is required to read plugin holdback list', reason='marker_invalid')
    try:
        client = account_deletion_firestore_client(firestore_client=firestore_client)
        snapshot = account_deletion_document(uid, firestore_client=client).get()
    except PluginHoldbackReadError:
        raise
    except Exception as exc:
        raise PluginHoldbackReadError(
            f'failed to read plugin holdback list: {type(exc).__name__}',
            reason='marker_read_failed',
        ) from exc

    exists: object = getattr(snapshot, 'exists', None)
    if not isinstance(exists, bool):
        raise PluginHoldbackReadError('account deletion marker snapshot is unreadable', reason='marker_invalid')
    if not exists:
        if require_marker:
            raise PluginHoldbackMarkerMissingError('account deletion marker is missing')
        return frozenset()

    try:
        marker_obj: object = snapshot.to_dict()
    except Exception as exc:
        raise PluginHoldbackReadError(
            f'failed to decode account deletion marker: {type(exc).__name__}',
            reason='marker_invalid',
        ) from exc
    if not isinstance(marker_obj, dict):
        raise PluginHoldbackReadError('account deletion marker payload is malformed', reason='marker_invalid')

    marker: dict[str, object] = cast(dict[str, object], marker_obj)
    if PRESERVE_PLUGIN_APP_IDS_FIELD not in marker:
        return frozenset()
    return validate_preserved_plugin_app_ids(marker[PRESERVE_PLUGIN_APP_IDS_FIELD], stored=True)


def _snapshot_doc_id(snapshot: Any) -> str:
    doc_id = getattr(snapshot, 'id', None)
    if isinstance(doc_id, str) and doc_id:
        return doc_id
    ref = getattr(snapshot, 'reference', None)
    ref_id = getattr(ref, 'id', None)
    if isinstance(ref_id, str) and ref_id:
        return ref_id
    raise PluginHoldbackReadError('global plugin holdback snapshot is missing document id', reason='store_read_failed')


def _read_snapshot_dict(snapshot: Any, *, missing_reason: str, invalid_reason: str, label: str) -> dict[str, object]:
    exists: object = getattr(snapshot, 'exists', None)
    if not isinstance(exists, bool):
        raise PluginHoldbackReadError(f'{label} snapshot is unreadable', reason=invalid_reason)
    if not exists:
        raise PluginHoldbackReadError(f'{label} is missing', reason=missing_reason)
    try:
        raw: object = snapshot.to_dict()
    except Exception as exc:
        raise PluginHoldbackReadError(
            f'failed to decode {label}: {type(exc).__name__}',
            reason=invalid_reason,
        ) from exc
    if not isinstance(raw, dict):
        raise PluginHoldbackReadError(f'{label} payload is malformed', reason=invalid_reason)
    return cast(dict[str, object], raw)


def _validate_manifest_payload(manifest: dict[str, object]) -> tuple[int, str, dict[str, tuple[int, str]]]:
    if manifest.get('schema_version') != PLUGIN_HOLDBACK_SCHEMA_VERSION:
        raise PluginHoldbackReadError(
            'global plugin holdback manifest schema_version mismatch', reason='manifest_invalid'
        )
    if manifest.get('shard_strategy') != PLUGIN_HOLDBACK_SHARD_STRATEGY:
        raise PluginHoldbackReadError(
            'global plugin holdback manifest shard_strategy mismatch', reason='manifest_invalid'
        )
    total_count = manifest.get('total_count')
    if not _is_non_negative_int(total_count):
        raise PluginHoldbackReadError(
            'global plugin holdback manifest total_count is invalid', reason='manifest_invalid'
        )
    assert isinstance(total_count, int)
    ids_sha256 = manifest.get('ids_sha256')
    if not _is_valid_sha256_hex(ids_sha256):
        raise PluginHoldbackReadError(
            'global plugin holdback manifest ids_sha256 is invalid', reason='manifest_invalid'
        )
    assert isinstance(ids_sha256, str)

    shards_raw = manifest.get('shards')
    if not isinstance(shards_raw, dict):
        raise PluginHoldbackReadError(
            'global plugin holdback manifest shards map is invalid', reason='manifest_invalid'
        )
    shards_dict = cast(dict[object, object], shards_raw)
    if set(shards_dict.keys()) != set(PLUGIN_HOLDBACK_SHARD_KEYS):
        raise PluginHoldbackReadError(
            'global plugin holdback manifest shards must cover exactly 0..f',
            reason='manifest_invalid',
        )

    parsed_shards: dict[str, tuple[int, str]] = {}
    shard_sum = 0
    for key in PLUGIN_HOLDBACK_SHARD_KEYS:
        entry = shards_dict.get(key)
        if not isinstance(entry, dict):
            raise PluginHoldbackReadError(
                'global plugin holdback manifest shard entry is invalid',
                reason='manifest_invalid',
            )
        entry_dict = cast(dict[str, object], entry)
        count = entry_dict.get('count')
        digest = entry_dict.get('sha256')
        if not _is_non_negative_int(count) or not _is_valid_sha256_hex(digest):
            raise PluginHoldbackReadError(
                'global plugin holdback manifest shard metadata is invalid',
                reason='manifest_invalid',
            )
        assert isinstance(count, int) and isinstance(digest, str)
        parsed_shards[key] = (count, digest)
        shard_sum += count

    if shard_sum != total_count:
        raise PluginHoldbackReadError(
            'global plugin holdback manifest total_count does not equal sum of shard counts',
            reason='count_mismatch',
        )
    return total_count, ids_sha256, parsed_shards


def _validate_shard_payload(
    shard_key: str,
    payload: dict[str, object],
    *,
    expected_count: int,
    expected_sha256: str,
) -> frozenset[str]:
    if payload.get('schema_version') != PLUGIN_HOLDBACK_SCHEMA_VERSION:
        raise PluginHoldbackReadError('global plugin holdback shard schema_version mismatch', reason='shard_invalid')
    if payload.get('shard') != shard_key:
        raise PluginHoldbackReadError('global plugin holdback shard identifier mismatch', reason='shard_invalid')
    declared_count = payload.get('count')
    declared_sha256 = payload.get('sha256')
    if not _is_non_negative_int(declared_count) or not _is_valid_sha256_hex(declared_sha256):
        raise PluginHoldbackReadError('global plugin holdback shard header is invalid', reason='shard_invalid')
    assert isinstance(declared_count, int) and isinstance(declared_sha256, str)

    raw_ids = payload.get('record_ids')
    if not isinstance(raw_ids, list):
        raise PluginHoldbackReadError('global plugin holdback shard record_ids must be a list', reason='shard_invalid')
    id_items = cast(list[object], raw_ids)

    if len(id_items) != declared_count or declared_count != expected_count:
        raise PluginHoldbackReadError(
            'global plugin holdback shard count does not match manifest',
            reason='count_mismatch',
        )

    validated: set[str] = set()
    for item in id_items:
        if not _is_valid_firestore_doc_id(item):
            raise PluginHoldbackReadError(
                'global plugin holdback shard contains invalid record id', reason='shard_invalid'
            )
        assert isinstance(item, str)
        if item in validated:
            raise PluginHoldbackReadError(
                'global plugin holdback shard contains duplicate record id', reason='shard_invalid'
            )
        if plugin_holdback_shard_key(item) != shard_key:
            raise PluginHoldbackReadError(
                'global plugin holdback shard contains record id belonging to another shard',
                reason='shard_invalid',
            )
        validated.add(item)

    actual_sha256 = compute_plugin_holdback_ids_sha256(validated)
    if declared_sha256 != expected_sha256 or actual_sha256 != expected_sha256:
        raise PluginHoldbackReadError(
            'global plugin holdback shard checksum mismatch',
            reason='checksum_mismatch',
        )
    return frozenset(validated)


def _fetch_snapshots_by_id(client: Any, refs: list[Any]) -> dict[str, Any]:
    try:
        snapshots = list(client.get_all(refs))
    except PluginHoldbackReadError:
        raise
    except Exception as exc:
        raise PluginHoldbackReadError(
            f'failed to read global plugin holdback store: {type(exc).__name__}',
            reason='store_read_failed',
        ) from exc
    by_id: dict[str, Any] = {}
    for snap in snapshots:
        by_id[_snapshot_doc_id(snap)] = snap
    return by_id


def _load_and_verify_global_store(
    *,
    firestore_client: Any | None = None,
) -> tuple[GlobalPluginHoldbackVerification, frozenset[str]]:
    """Read and cryptographically verify ``_manifest`` + all 16 shards in one ``get_all`` RPC.

    Verifies manifest schema, all 16 shard keys, per-shard count & SHA-256, total count across
    all shards, and global aggregate ``ids_sha256``. Raises ``PluginHoldbackReadError`` with a
    bounded ``reason`` slug on any missing doc, read failure, count mismatch, or checksum mismatch.
    """
    try:
        client = account_deletion_firestore_client(firestore_client=firestore_client)
        collection = client.collection(PLUGIN_HOLDBACK_COLLECTION)
        refs = [collection.document(PLUGIN_HOLDBACK_MANIFEST_DOC_ID)] + [
            collection.document(plugin_holdback_shard_doc_id(shard_key)) for shard_key in PLUGIN_HOLDBACK_SHARD_KEYS
        ]
    except PluginHoldbackReadError:
        raise
    except Exception as exc:
        raise PluginHoldbackReadError(
            f'failed to open global plugin holdback store: {type(exc).__name__}',
            reason='store_read_failed',
        ) from exc

    snapshots = _fetch_snapshots_by_id(client, refs)
    manifest_snap = snapshots.get(PLUGIN_HOLDBACK_MANIFEST_DOC_ID)
    if manifest_snap is None:
        raise PluginHoldbackReadError('global plugin holdback manifest snapshot missing', reason='manifest_missing')
    manifest_payload = _read_snapshot_dict(
        manifest_snap,
        missing_reason='manifest_missing',
        invalid_reason='manifest_invalid',
        label='global plugin holdback manifest',
    )
    total_count, expected_global_sha256, manifest_shards = _validate_manifest_payload(manifest_payload)

    all_ids: set[str] = set()
    shard_counts: dict[str, int] = {}
    for shard_key in PLUGIN_HOLDBACK_SHARD_KEYS:
        doc_id = plugin_holdback_shard_doc_id(shard_key)
        shard_snap = snapshots.get(doc_id)
        if shard_snap is None:
            raise PluginHoldbackReadError('global plugin holdback shard snapshot missing', reason='shard_missing')
        shard_payload = _read_snapshot_dict(
            shard_snap,
            missing_reason='shard_missing',
            invalid_reason='shard_invalid',
            label='global plugin holdback shard',
        )
        expected_count, expected_sha256 = manifest_shards[shard_key]
        shard_ids = _validate_shard_payload(
            shard_key,
            shard_payload,
            expected_count=expected_count,
            expected_sha256=expected_sha256,
        )
        shard_counts[shard_key] = len(shard_ids)
        all_ids.update(shard_ids)

    if len(all_ids) != total_count:
        raise PluginHoldbackReadError(
            'global plugin holdback total count mismatch across shards',
            reason='count_mismatch',
        )
    actual_global_sha256 = compute_plugin_holdback_ids_sha256(all_ids)
    if actual_global_sha256 != expected_global_sha256:
        raise PluginHoldbackReadError(
            'global plugin holdback aggregate checksum mismatch',
            reason='checksum_mismatch',
        )
    verification = GlobalPluginHoldbackVerification(
        total_count=total_count,
        ids_sha256=actual_global_sha256,
        shard_counts=shard_counts,
    )
    return verification, frozenset(all_ids)


def read_global_preserved_plugin_app_ids(
    candidate_ids: Collection[str],
    *,
    firestore_client: Any | None = None,
) -> frozenset[str]:
    """Return the subset of ``candidate_ids`` protected by the global restricted holdback store.

    Verifies the full store (``_manifest`` + all 16 shards, counts, per-shard SHA-256, and
    global ``ids_sha256``) in one batched ``get_all`` RPC before returning. Fails closed with
    ``PluginHoldbackReadError`` on any missing doc, read failure, count mismatch, or checksum
    mismatch. Skips reading the store when ``candidate_ids`` is empty.
    """
    validated_candidates = validate_preserved_plugin_app_ids(candidate_ids, error_reason='candidate_invalid')
    if not validated_candidates:
        return frozenset()
    _verification, verified_ids = _load_and_verify_global_store(firestore_client=firestore_client)
    return frozenset(validated_candidates & verified_ids)


def verify_global_plugin_holdback_store(
    *,
    firestore_client: Any | None = None,
) -> GlobalPluginHoldbackVerification:
    """Verify the entire global holdback store (``_manifest`` + all 16 shards + global SHA-256)."""
    verification, _verified_ids = _load_and_verify_global_store(firestore_client=firestore_client)
    return verification


def build_global_plugin_holdback_documents(
    record_ids: Collection[str],
    *,
    updated_at: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Build deterministic ``_manifest`` and 16 shard payloads for ``record_ids``."""
    validated = validate_preserved_plugin_app_ids(record_ids)
    ts = updated_at or datetime.now(timezone.utc)
    buckets: dict[str, list[str]] = {key: [] for key in PLUGIN_HOLDBACK_SHARD_KEYS}
    for record_id in sorted(validated):
        buckets[plugin_holdback_shard_key(record_id)].append(record_id)

    manifest_shards: dict[str, dict[str, Any]] = {}
    shard_docs: dict[str, dict[str, Any]] = {}
    for shard_key in PLUGIN_HOLDBACK_SHARD_KEYS:
        ids = buckets[shard_key]
        digest = compute_plugin_holdback_ids_sha256(ids)
        manifest_shards[shard_key] = {'count': len(ids), 'sha256': digest}
        shard_docs[plugin_holdback_shard_doc_id(shard_key)] = {
            'schema_version': PLUGIN_HOLDBACK_SCHEMA_VERSION,
            'shard': shard_key,
            'count': len(ids),
            'sha256': digest,
            'record_ids': ids,
            'updated_at': ts,
        }

    manifest_doc: dict[str, Any] = {
        'schema_version': PLUGIN_HOLDBACK_SCHEMA_VERSION,
        'shard_strategy': PLUGIN_HOLDBACK_SHARD_STRATEGY,
        'total_count': len(validated),
        'ids_sha256': compute_plugin_holdback_ids_sha256(validated),
        'shards': manifest_shards,
        'updated_at': ts,
    }
    return manifest_doc, shard_docs


def _read_verified_store_from_manifest_in_transaction(
    collection: Any,
    transaction: Any,
    manifest_snap: Any,
) -> tuple[int, str, set[str]]:
    manifest_payload = _read_snapshot_dict(
        manifest_snap,
        missing_reason='manifest_missing',
        invalid_reason='manifest_invalid',
        label='global plugin holdback manifest',
    )
    total_count, expected_global_sha256, manifest_shards = _validate_manifest_payload(manifest_payload)

    all_existing: set[str] = set()
    for shard_key in PLUGIN_HOLDBACK_SHARD_KEYS:
        shard_ref = collection.document(plugin_holdback_shard_doc_id(shard_key))
        shard_snap = shard_ref.get(transaction=transaction)
        shard_payload = _read_snapshot_dict(
            shard_snap,
            missing_reason='shard_missing',
            invalid_reason='shard_invalid',
            label='global plugin holdback shard',
        )
        expected_count, expected_sha256 = manifest_shards[shard_key]
        shard_ids = _validate_shard_payload(
            shard_key,
            shard_payload,
            expected_count=expected_count,
            expected_sha256=expected_sha256,
        )
        all_existing.update(shard_ids)

    if len(all_existing) != total_count:
        raise PluginHoldbackReadError(
            'global plugin holdback total count mismatch across shards',
            reason='count_mismatch',
        )
    actual_global_sha256 = compute_plugin_holdback_ids_sha256(all_existing)
    if actual_global_sha256 != expected_global_sha256:
        raise PluginHoldbackReadError(
            'global plugin holdback aggregate checksum mismatch',
            reason='checksum_mismatch',
        )
    return total_count, expected_global_sha256, all_existing


def _read_existing_store_in_transaction(
    collection: Any,
    transaction: Any,
) -> tuple[bool, set[str]]:
    """Read and integrity-verify any existing global holdback store inside ``transaction``.

    Returns ``(exists, existing_ids)``. When ``_manifest`` exists, validates it and all 16
    shards fail-closed. When ``_manifest`` is absent, also inspects all 16 shards so a
    partially damaged store (missing manifest, intact shards) still refuses to shrink while
    allowing recovery with a full superset file.
    """
    manifest_ref = collection.document(PLUGIN_HOLDBACK_MANIFEST_DOC_ID)
    manifest_snap = manifest_ref.get(transaction=transaction)
    manifest_exists: object = getattr(manifest_snap, 'exists', None)
    if not isinstance(manifest_exists, bool):
        raise PluginHoldbackReadError(
            'global plugin holdback manifest snapshot is unreadable',
            reason='manifest_invalid',
        )
    if manifest_exists:
        _total_count, _expected_sha, all_existing = _read_verified_store_from_manifest_in_transaction(
            collection,
            transaction,
            manifest_snap,
        )
        return True, all_existing

    surviving_ids: set[str] = set()
    any_shard_exists = False
    for shard_key in PLUGIN_HOLDBACK_SHARD_KEYS:
        shard_ref = collection.document(plugin_holdback_shard_doc_id(shard_key))
        shard_snap = shard_ref.get(transaction=transaction)
        shard_exists: object = getattr(shard_snap, 'exists', None)
        if not isinstance(shard_exists, bool):
            raise PluginHoldbackReadError(
                'global plugin holdback shard snapshot is unreadable',
                reason='shard_invalid',
            )
        if not shard_exists:
            continue
        any_shard_exists = True
        shard_payload = _read_snapshot_dict(
            shard_snap,
            missing_reason='shard_missing',
            invalid_reason='shard_invalid',
            label='global plugin holdback shard',
        )
        shard_ids = validate_preserved_plugin_app_ids(
            shard_payload.get('record_ids'),
            stored=True,
            error_reason='shard_invalid',
        )
        surviving_ids.update(shard_ids)
    return any_shard_exists, surviving_ids


def write_global_plugin_holdback_store(
    record_ids: Collection[str],
    *,
    firestore_client: Any | None = None,
    updated_at: datetime | None = None,
    allow_shrink: bool = False,
) -> GlobalPluginHoldbackVerification:
    """Atomically write ``_manifest`` and all 16 shards in one Firestore transaction.

    When ``allow_shrink`` is False (the default), refuses to drop any record ID already held in
    an existing store so shrinking can happen only through ``remove_global_plugin_holdback_ids``.
    """
    validated = validate_preserved_plugin_app_ids(record_ids)
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    collection = client.collection(PLUGIN_HOLDBACK_COLLECTION)
    manifest_doc, shard_docs = build_global_plugin_holdback_documents(validated, updated_at=updated_at)

    @firestore.transactional
    def _commit(transaction: Any) -> None:
        if not allow_shrink:
            exists, existing_ids = _read_existing_store_in_transaction(collection, transaction)
            if exists:
                missing_count = len(existing_ids - validated)
                if missing_count:
                    raise ValueError(
                        f'seed refuses to shrink global plugin holdback store: {missing_count} existing record_id(s) '
                        'are missing from the new file; use remove instead'
                    )
        transaction.set(collection.document(PLUGIN_HOLDBACK_MANIFEST_DOC_ID), manifest_doc)
        for doc_id, payload in shard_docs.items():
            transaction.set(collection.document(doc_id), payload)

    run_transactional(client, _commit, transient=True)
    return GlobalPluginHoldbackVerification(
        total_count=int(manifest_doc['total_count']),
        ids_sha256=str(manifest_doc['ids_sha256']),
        shard_counts={k: int(v['count']) for k, v in cast(dict[str, dict[str, Any]], manifest_doc['shards']).items()},
    )


def remove_global_plugin_holdback_ids(
    ids_to_remove: Collection[str],
    *,
    firestore_client: Any | None = None,
    updated_at: datetime | None = None,
) -> GlobalPluginHoldbackRemovalResult:
    """Atomically remove record IDs from the global holdback store and update counts + checksums."""
    validated_remove = validate_preserved_plugin_app_ids(ids_to_remove)
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    collection = client.collection(PLUGIN_HOLDBACK_COLLECTION)
    ts = updated_at or datetime.now(timezone.utc)

    @firestore.transactional
    def _remove(transaction: Any) -> GlobalPluginHoldbackRemovalResult:
        manifest_ref = collection.document(PLUGIN_HOLDBACK_MANIFEST_DOC_ID)
        manifest_snap = manifest_ref.get(transaction=transaction)
        total_count, expected_global_sha256, all_existing = _read_verified_store_from_manifest_in_transaction(
            collection,
            transaction,
            manifest_snap,
        )

        removed = all_existing & validated_remove
        remaining = all_existing - validated_remove
        if removed:
            new_manifest, new_shards = build_global_plugin_holdback_documents(remaining, updated_at=ts)
            affected_shards = {plugin_holdback_shard_key(record_id) for record_id in removed}
            transaction.set(manifest_ref, new_manifest)
            for shard_key in sorted(affected_shards):
                doc_id = plugin_holdback_shard_doc_id(shard_key)
                transaction.set(collection.document(doc_id), new_shards[doc_id])
            new_sha256 = str(new_manifest['ids_sha256'])
        else:
            new_sha256 = expected_global_sha256

        return GlobalPluginHoldbackRemovalResult(
            before_count=total_count,
            removed_count=len(removed),
            not_found_count=len(validated_remove - removed),
            after_count=len(remaining),
            ids_sha256=new_sha256,
        )

    return cast(GlobalPluginHoldbackRemovalResult, run_transactional(client, _remove, transient=True))


def resolve_preserved_plugin_app_ids(
    uid: str,
    *,
    creator_app_ids: Collection[str],
    firestore_client: Any | None = None,
    require_marker: bool = False,
    log_on_error: bool = False,
) -> frozenset[str]:
    """Resolve the effective preserved creator-app IDs as ``marker_ids | global_matched_ids``.

    - Always validates the per-account marker (failing closed on missing marker when
      ``require_marker=True`` or on any malformed/unreadable marker).
    - Reads the global restricted store ONLY when ``creator_app_ids`` is non-empty, so an
      outage in the global store never delays accounts that own zero ``plugins_data`` records.
    - When ``log_on_error=True``, emits ``event=account_deletion_plugin_holdback_unavailable``
      before re-raising so both missing-marker stops and global store outages alert within <1h.
    """
    try:
        marker_ids = read_preserved_plugin_app_ids(
            uid,
            firestore_client=firestore_client,
            require_marker=require_marker,
        )
        global_ids = (
            read_global_preserved_plugin_app_ids(creator_app_ids, firestore_client=firestore_client)
            if creator_app_ids
            else frozenset()
        )
        return marker_ids | global_ids
    except PluginHoldbackReadError as exc:
        if log_on_error:
            log_plugin_holdback_unavailable(
                reason=exc.reason,
                source='wipe',
                uid=uid,
                error_type=type(exc).__name__,
            )
        raise


def resolve_preserved_plugin_app_ids_for_account(
    uid: str,
    *,
    app_client: Any | None = None,
    firestore_client: Any | None = None,
    require_marker: bool = False,
    log_on_error: bool = True,
) -> frozenset[str]:
    """Entry-gate holdback resolver for ``background_wipe_user_data``.

    Validates the account's deletion marker first (so a missing marker always reports
    ``marker_missing`` and never fabricates a marker), then enumerates creator-owned
    ``plugins_data`` document IDs and, when non-empty, intersects them with the verified
    global holdback store. Returns ``marker_ids | global_matched_ids``.
    """
    try:
        marker_ids = read_preserved_plugin_app_ids(
            uid,
            firestore_client=firestore_client,
            require_marker=require_marker,
        )
        try:
            owned_ids = creator_owned_app_ids(uid, client=app_client)
        except PluginHoldbackReadError:
            raise
        except Exception as exc:
            raise PluginHoldbackReadError(
                f'failed to list creator-owned apps: {type(exc).__name__}',
                reason='creator_apps_read_failed',
            ) from exc
        global_ids = (
            read_global_preserved_plugin_app_ids(owned_ids, firestore_client=firestore_client)
            if owned_ids
            else frozenset()
        )
        return marker_ids | global_ids
    except PluginHoldbackReadError as exc:
        if log_on_error:
            log_plugin_holdback_unavailable(
                reason=exc.reason,
                source='wipe',
                uid=uid,
                error_type=type(exc).__name__,
            )
        raise


__all__ = [
    'GlobalPluginHoldbackRemovalResult',
    'GlobalPluginHoldbackVerification',
    'PLUGIN_HOLDBACK_COLLECTION',
    'PLUGIN_HOLDBACK_MANIFEST_DOC_ID',
    'PLUGIN_HOLDBACK_SCHEMA_VERSION',
    'PLUGIN_HOLDBACK_SHARD_KEYS',
    'PLUGIN_HOLDBACK_SHARD_STRATEGY',
    'PLUGIN_HOLDBACK_UNAVAILABLE_EVENT',
    'PRESERVE_PLUGIN_APP_IDS_FIELD',
    'PluginHoldbackMarkerMissingError',
    'PluginHoldbackReadError',
    'build_global_plugin_holdback_documents',
    'compute_plugin_holdback_ids_sha256',
    'log_plugin_holdback_unavailable',
    'plugin_holdback_shard_doc_id',
    'plugin_holdback_shard_key',
    'read_global_preserved_plugin_app_ids',
    'read_preserved_plugin_app_ids',
    'remove_global_plugin_holdback_ids',
    'resolve_preserved_plugin_app_ids',
    'resolve_preserved_plugin_app_ids_for_account',
    'validate_preserved_plugin_app_ids',
    'verify_global_plugin_holdback_store',
    'write_global_plugin_holdback_store',
]
