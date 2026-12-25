"""How far the erasure of a deleted recording is, and which files outlive it.

A file of a deleted recording can hold speech of another conversation too, or may, as far as we can prove. It stays
then, and the emptied recording keeps a link to it: where it is, why and since when, never words. The link is
written before the batch row that led to the file goes. A recording with such a link never counts as finished.
"""

from datetime import datetime, timezone
from typing import Any, Iterable

from google.cloud import firestore

# On a recording whose words its owner's deletion erases. OWED: decided, the words are still there. FILES_OWED:
# the words are gone, committed with the first and the delayed batch purge they owe. ERASED is written only after
# both, when nothing is left anywhere. FILES_KEPT: all is gone but the files in KEPT_FIELD.
STATE_FIELD = 'v3_text_erasure'
OWED, FILES_OWED, ERASED, FILES_KEPT = 'owed', 'files_owed', 'erased', 'files_kept'
EMPTIED = frozenset({FILES_OWED, ERASED, FILES_KEPT})
KEPT_FIELD = 'v3_audio_purge_kept'


def link(reason: str, **where: Any) -> dict[str, Any]:
    """``where``: the ``path`` of an original upload, or the ``unit`` and ``namespace`` of a batch unit."""
    return {**where, 'reason': str(reason), 'at': datetime.now(timezone.utc)}


def file_of(entry: dict[str, Any]) -> str:
    return entry.get('path') or entry['unit']


def change_links(client: Any, uid: str, cid: str, *, add: Iterable[dict] = (), remove: Iterable[str] = ()) -> None:
    """Change the links of one emptied recording, and with them its state once that has settled."""
    ref = client.collection('users').document(uid).collection('conversations').document(cid)

    @firestore.transactional
    def write(tx):
        row = ref.get(transaction=tx).to_dict() or {}
        links = [entry for entry in row.get(KEPT_FIELD) or () if file_of(entry) not in remove]
        known = {(file_of(entry), entry.get('content_id')) for entry in links}
        links += [entry for entry in add if (file_of(entry), entry.get('content_id')) not in known]
        if not row.get(STATE_FIELD) or links == (row.get(KEPT_FIELD) or []):
            return
        patch: dict[str, Any] = {KEPT_FIELD: links or firestore.DELETE_FIELD}
        if row[STATE_FIELD] in (ERASED, FILES_KEPT):
            patch[STATE_FIELD] = FILES_KEPT if links else ERASED
        tx.update(ref, patch)

    write(client.transaction())
