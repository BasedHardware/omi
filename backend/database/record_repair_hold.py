"""Exact, secret-backed membership for reversible record repair holds.

The membership is runtime input, never recording state. Enabled configurations
fail closed when missing, malformed, or pinned to a different revision.
"""

import json
import os

MAX_MANIFEST_BYTES = 128 * 1024
MAX_MEMBERS = 512


class InvalidRepairHoldConfiguration(ValueError):
    """The enabled hold does not have a valid exact-membership input."""


def _manifest_paths():
    expected_revision = os.getenv('RECORD_REPAIR_HOLD_REVISION', '').strip()
    raw = os.getenv('RECORD_REPAIR_HOLD_MANIFEST_JSON', '')
    if not expected_revision and not raw:
        return None
    if not expected_revision or not raw or len(raw.encode()) > MAX_MANIFEST_BYTES:
        raise InvalidRepairHoldConfiguration('record repair hold input missing or oversized')
    try:
        manifest = json.loads(raw)
    except (TypeError, ValueError) as error:
        raise InvalidRepairHoldConfiguration('record repair hold input is invalid') from error
    if (
        not isinstance(manifest, dict)
        or type(manifest.get('version')) is not int
        or manifest['version'] != 1
        or manifest.get('revision') != expected_revision
    ):
        raise InvalidRepairHoldConfiguration('record repair hold revision mismatch')
    paths = manifest.get('paths')
    if not isinstance(paths, list) or not paths or len(paths) > MAX_MEMBERS:
        raise InvalidRepairHoldConfiguration('record repair hold membership is invalid')
    if any(
        not isinstance(path, str)
        or path != path.strip()
        or len(path) > 3072
        or (parts := path.split('/'))[0:1] != ['users']
        or len(parts) != 4
        or parts[2] != 'conversations'
        or not parts[1]
        or not parts[3]
        for path in paths
    ):
        raise InvalidRepairHoldConfiguration('record repair hold membership is invalid')
    if len(set(paths)) != len(paths):
        raise InvalidRepairHoldConfiguration('record repair hold membership is not unique')
    return frozenset(paths)


def is_held(uid: str, cid: str) -> bool:
    """Check one canonical conversation path without logging or persisting it."""
    paths = _manifest_paths()
    if paths is None:
        return False
    return f'users/{uid}/conversations/{cid}' in paths


def suppress_transition(uid: str, cid: str) -> bool:
    """Keep accepting producer custody even when a broken pin prevents sealing or reopening."""
    try:
        return is_held(uid, cid)
    except InvalidRepairHoldConfiguration:
        return True
