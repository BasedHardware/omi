"""Fail-closed holdback list for creator-owned ``plugins_data`` records during account deletion.

During an active security or legal investigation, specific creator-owned ``plugins_data``
document IDs may be held back on the server-owned ``account_deletions/{uid}`` marker under
``preserve_plugin_app_ids``. If the marker or preserve list cannot be read or validated,
account deletion stops before erasing any data.
"""

from __future__ import annotations

from typing import Any, cast

from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client

PRESERVE_PLUGIN_APP_IDS_FIELD = 'preserve_plugin_app_ids'


class PluginHoldbackReadError(RuntimeError):
    """The creator-app holdback list on ``account_deletions/{uid}`` could not be read or validated."""


class PluginHoldbackMarkerMissingError(PluginHoldbackReadError):
    """``account_deletions/{uid}`` is absent when an authoritative deletion marker is required."""


def _is_valid_firestore_doc_id(value: object) -> bool:
    if not isinstance(value, str) or not value or value != value.strip():
        return False
    if value in {'.', '..'} or '/' in value or '\x00' in value:
        return False
    if value.startswith('__') and value.endswith('__'):
        return False
    return not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def validate_preserved_plugin_app_ids(raw_ids: object, *, stored: bool = False) -> frozenset[str]:
    """Strictly validate a sequence/set of creator app IDs to preserve.

    Rejects bare strings, mappings, ``None``, non-string elements, empty or whitespace-padded
    IDs, control characters, path separators, and Firestore-reserved document IDs so a
    misconfigured holdback value fails closed instead of silently erasing preserved records.
    """
    if stored:
        if not isinstance(raw_ids, list):
            raise PluginHoldbackReadError(f'{PRESERVE_PLUGIN_APP_IDS_FIELD} must be a list of app ids')
        items: list[object] = cast(list[object], raw_ids)
    else:
        if not isinstance(raw_ids, (list, tuple, set, frozenset)):
            raise PluginHoldbackReadError(f'{PRESERVE_PLUGIN_APP_IDS_FIELD} must be a collection of app ids')
        items = list(cast(list[object] | tuple[object, ...] | set[object] | frozenset[object], raw_ids))

    validated: set[str] = set()
    for item in items:
        if not _is_valid_firestore_doc_id(item):
            raise PluginHoldbackReadError(f'{PRESERVE_PLUGIN_APP_IDS_FIELD} contains an invalid app id')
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
        raise PluginHoldbackReadError('uid is required to read plugin holdback list')
    try:
        client = account_deletion_firestore_client(firestore_client=firestore_client)
        snapshot = account_deletion_document(uid, firestore_client=client).get()
    except PluginHoldbackReadError:
        raise
    except Exception as exc:
        raise PluginHoldbackReadError(f'failed to read plugin holdback list: {type(exc).__name__}') from exc

    exists: object = getattr(snapshot, 'exists', None)
    if not isinstance(exists, bool):
        raise PluginHoldbackReadError('account deletion marker snapshot is unreadable')
    if not exists:
        if require_marker:
            raise PluginHoldbackMarkerMissingError('account deletion marker is missing')
        return frozenset()

    try:
        marker_obj: object = snapshot.to_dict()
    except Exception as exc:
        raise PluginHoldbackReadError(f'failed to decode account deletion marker: {type(exc).__name__}') from exc
    if not isinstance(marker_obj, dict):
        raise PluginHoldbackReadError('account deletion marker payload is malformed')

    marker: dict[str, object] = cast(dict[str, object], marker_obj)
    if PRESERVE_PLUGIN_APP_IDS_FIELD not in marker:
        return frozenset()
    return validate_preserved_plugin_app_ids(marker[PRESERVE_PLUGIN_APP_IDS_FIELD], stored=True)


__all__ = [
    'PRESERVE_PLUGIN_APP_IDS_FIELD',
    'PluginHoldbackMarkerMissingError',
    'PluginHoldbackReadError',
    'read_preserved_plugin_app_ids',
    'validate_preserved_plugin_app_ids',
]
