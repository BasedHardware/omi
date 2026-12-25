"""Which batch units of a deleted recording another conversation still needs.

One uploaded unit can hold speech of several recordings, and its job and artifacts list all of them. The purge of
one recording leaves such a unit whole while another of them is living. A lookup that fails raises, so the purge
stays owed. A conversation that is no raw recording is purged as before: this never answers for it.
"""

from typing import Any, Iterable, Mapping

from google.cloud import firestore

from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.conversation_tombstones import OWNER_DELETED_FIELD

MAX_REDIRECTS = 16
# On an emptied recording: original uploads that could not be proven to be its own, as path, upload and reason.
KEPT_ORIGINALS_FIELD = 'kept_original_uploads'


class SharedUnits:
    def __init__(self, client: Any, uid: str, namespace: str, members: Iterable[str]):
        self._client, self._namespace = client, namespace
        self._user = client.collection('users').document(uid)
        self._members = frozenset(members)
        self._rows: dict[str, Mapping[str, Any]] = {}
        self._needed: dict[str, bool] = {}
        self._units: dict[str, frozenset[str]] = {}

    def _row(self, cid: str) -> Mapping[str, Any]:
        if cid not in self._rows:
            snapshot = self._user.collection('conversations').document(cid).get()
            self._rows[cid] = {**(snapshot.to_dict() or {}), 'exists': True} if snapshot.exists else {}
        return self._rows[cid]

    def _living(self, cid: str) -> bool:
        """Whether the words of ``cid`` still have a reader, or were kept because no owner deleted them."""
        seen: set[str] = set()
        while cid not in self._members:
            row = self._row(cid)
            if cid in seen or len(seen) >= MAX_REDIRECTS:
                raise ValueError('merge redirects do not end')
            seen.add(cid)
            if target := row.get('sync_merged_into'):
                cid = target
                continue
            if not row or not row.get('deleted'):
                return bool(row)  # No row: whatever it held went with it, or moved on.
            tombstone = self._user.collection(TOMBSTONES).document(cid).get().to_dict() or {}
            return not (row.get('v3_text_erasure') or tombstone.get(OWNER_DELETED_FIELD))
        return False

    def _outputs(self, *rows: Mapping[str, Any]) -> frozenset[str]:
        ids: set[Any] = set()
        for row in rows:
            ids.update((row.get('conversation_id'), (row.get('item') or {}).get('conversation_id')))
            ids.update(row.get('conversation_ids') or ())
            ids.update(row.get('source_conversation_ids') or ())
            ids.update(entry.get('conversation_id') for entry in row.get('entries') or () if isinstance(entry, dict))
            for receipt in (row.get('projection') or {}, *(row.get('projection_parts') or {}).values()):
                ids.add(receipt.get('conversation_id'))
                ids.update(output.get('conversation_id') for output in receipt.get('size_rollover_outputs') or ())
        return frozenset(cid for cid in ids if isinstance(cid, str) and cid and '/' not in cid)

    def _unit(self, segment: str) -> frozenset[str]:
        if segment not in self._units:
            tables = ('jobs', 'results')
            refs = [self._client.collection(f'{self._namespace}_{table}').document(segment) for table in tables]
            self._units[segment] = self._outputs(*(ref.get().to_dict() or {} for ref in refs))
        return self._units[segment]

    def fed_by(self, intake: Mapping[str, Any]) -> frozenset[str]:
        """The conversations an upload fed, as far as its rows still tell."""
        return self._outputs(intake).union(*(self._unit(segment) for segment in intake.get('segment_ids') or ()))

    def erased(self, cid: str) -> bool:
        """Whether the owner's deletion erased the words of this very recording, not of one it was merged into."""
        return bool(self._row(cid).get('v3_text_erasure'))

    def owner_erased_member(self) -> bool:
        return any(map(self.erased, self._members))

    def note_kept_originals(self, originals: list[dict[str, Any]]) -> None:
        """Leave the way to originals that stay on the emptied recording. Ids and paths, no words."""
        for cid in filter(self.erased, self._members):
            row = self._user.collection('conversations').document(cid)
            row.update({KEPT_ORIGINALS_FIELD: firestore.ArrayUnion(originals)})

    def keep(self, owners: Iterable[str], data: Mapping[str, Any], *segments: str | None) -> bool:
        """Whether a row that matched ``owners`` (members of this purge), or a unit it names, has to stay."""
        if not all(self._row(owner).get('recording') is True for owner in owners):
            return False
        outputs = self._outputs(data).union(*(self._unit(segment) for segment in segments if segment))
        for cid in outputs:
            if cid not in self._needed:
                self._needed[cid] = self._living(cid)
        return any(self._needed[cid] for cid in outputs)
