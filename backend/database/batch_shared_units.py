"""Which batch units of a deleted recording another conversation still needs.

One uploaded unit can hold speech of several recordings, and its job and artifacts list all of them. The purge of
one recording leaves such a unit whole while another of them is living. A lookup that fails raises, so the purge
stays owed. A conversation that is no raw recording is purged as before: this never answers for it.
"""

from typing import Any, Iterable, Mapping

from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.conversation_tombstones import OWNER_DELETED_FIELD

MAX_REDIRECTS = 16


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
            fields = ['recording', 'deleted', 'sync_merged_into', 'v3_text_erasure']
            snapshot = self._user.collection('conversations').document(cid).get(fields)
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

    def keep(self, owners: Iterable[str], data: Mapping[str, Any], *segments: str | None) -> bool:
        """Whether a row that matched ``owners`` (members of this purge), or a unit it names, has to stay."""
        if not all(self._row(owner).get('recording') is True for owner in owners):
            return False
        outputs = self._outputs(data).union(*(self._unit(segment) for segment in segments if segment))
        for cid in outputs:
            if cid not in self._needed:
                self._needed[cid] = self._living(cid)
        return any(self._needed[cid] for cid in outputs)
