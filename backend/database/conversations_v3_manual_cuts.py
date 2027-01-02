"""Owner-level manual end instants for v3 conversations (reliability experiment ``end_open_conversation``).

A cut is the server time at which the wearer asked to end the conversation in
progress. It holds no content. The builder reads the cuts that fall inside the
span it loaded and starts a new conversation at each one.

A legacy cut that carries live words also carries ``end_recording``, the few row attributes
of the listening session's recording that a conversation is built with (no content). The builder reads it,
with the live words, to write the ended conversation before any stored text has landed
(``utils/conversations/v3/end_record.py``). Off, the field is never written or read.
"""

import json
from datetime import datetime, timezone

from google.cloud.firestore_v1 import FieldFilter

from database._client import get_firestore_client
from utils import encryption

COLLECTION = 'conversation_v3_manual_cuts'
READ_LIMIT = 200


def _cuts(client, uid):
    return client.collection('users').document(uid).collection(COLLECTION)


TAIL_FIELD = 'live_tail'


def record(uid, at, *, firestore_client=None) -> str:
    """Store the End instant without display text and return its id."""
    client = firestore_client or get_firestore_client()
    ref = _cuts(client, uid).document()
    row = {'at': at, 'created_at': datetime.now(timezone.utc), 'source': 'client_finalize'}
    ref.set(row)
    return ref.id


RECORDING_FIELD = 'end_recording'
# Ends an End-woken builder pass looks at for a conversation still to be written: a few minutes' worth.
RECENT_LIMIT = 20


def recent_with_words(uid, since, *, firestore_client=None) -> list[dict]:
    """The cuts at or after ``since`` that carry both live words and recording attributes, oldest first.

    Each is ``{'at', 'lines', 'recording'}`` with the words decrypted. One range read on the cut time
    (``RECENT_LIMIT`` rows at most); a cut whose words cannot be read is left out.
    """
    client = firestore_client or get_firestore_client()
    rows = _cuts(client, uid).where(filter=FieldFilter('at', '>=', since)).order_by('at').limit(RECENT_LIMIT).stream()
    found = []
    for row in rows:
        data = row.to_dict() or {}
        at, stored, recording = data.get('at'), data.get(TAIL_FIELD), data.get(RECORDING_FIELD)
        if not isinstance(at, datetime) or not isinstance(stored, str) or not stored or not isinstance(recording, dict):
            continue
        lines = json.loads(encryption.decrypt(stored, uid))
        if isinstance(lines, list) and lines:
            found.append({'at': at, 'lines': lines, 'recording': recording})
    return found


def around(uid, at, *, firestore_client=None) -> tuple[datetime | None, datetime | None]:
    """The last cut at or before ``at`` and the first cut after it (two one-row reads)."""
    client = firestore_client or get_firestore_client()

    def one(query):
        for row in query.limit(1).stream():
            value = (row.to_dict() or {}).get('at')
            return value if isinstance(value, datetime) else None
        return None

    cuts = _cuts(client, uid)
    before = one(cuts.where(filter=FieldFilter('at', '<=', at)).order_by('at', direction='DESCENDING'))
    after = one(cuts.where(filter=FieldFilter('at', '>', at)).order_by('at'))
    return before, after


def load(uid, since, *, firestore_client=None) -> list[datetime]:
    """Cuts at or after ``since``, oldest first."""
    client = firestore_client or get_firestore_client()
    rows = _cuts(client, uid).where(filter=FieldFilter('at', '>=', since)).order_by('at').limit(READ_LIMIT).stream()
    return [at for at in ((row.to_dict() or {}).get('at') for row in rows) if isinstance(at, datetime)]
