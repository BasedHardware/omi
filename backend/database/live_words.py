"""Read the current account and recording routes for optional display admission."""

from google.cloud.firestore_v1 import FieldFilter

from ._client import db
from .users import is_byok_active


def live_words_uses_omi_recognizer(uid: str) -> bool:
    """Read current routing without the startup cache or any conversation content."""
    user = db.collection('users').document(uid)
    snapshot = user.get(
        field_paths=['transcription_preferences.uses_custom_stt', 'byok.active', 'byok.last_seen_at'],
        retry=None,
        timeout=3,
    )
    data = snapshot.to_dict() or {}
    # Pass the live heartbeat fields so a cached inactive answer cannot authorize a dial.
    if is_byok_active(uid, user_data=data):
        return False
    if (data.get('transcription_preferences') or {}).get('uses_custom_stt') is not False:
        return False

    # A new recording can precede the preference write. Do not order by
    # created_at, which would hide open rows missing that field.
    limit = 8
    rows = (
        user.collection('conversations')
        .where(filter=FieldFilter('status', '==', 'in_progress'))
        .limit(limit)
        .select(['uses_custom_stt', 'deleted', 'v3_derived'])
        .stream(retry=None, timeout=3)
    )
    for count, snapshot in enumerate(rows, 1):
        if count == limit:
            return False  # The bounded read cannot establish that there are no more rows.
        row = snapshot.to_dict() or {}
        if row.get('deleted') is True or row.get('v3_derived') is True:
            continue
        if row.get('uses_custom_stt') is not False:
            return False
    return True
