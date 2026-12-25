"""Which batch units of a deleted recording another conversation still needs.

One uploaded unit can hold speech of several recordings, and its job and artifacts list all of them. The purge of
one recording leaves such a unit whole while another of them is living. A lookup that fails raises, so the purge
stays owed. A conversation that is no raw recording is purged as before: this never answers for it.
"""

from typing import Any, Iterable, Mapping

from database import batch_pipeline_privacy_queries as queries
from database.batch_kept_files import STATE_FIELD, change_links, link
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.conversation_tombstones import OWNER_DELETED_FIELD
from utils.observability.recording_text_reasons import OriginalOutcome as Outcome

MAX_REDIRECTS = 16


class SharedUnits:
    def __init__(self, client: Any, uid: str, namespace: str, members: Iterable[str]):
        self._client, self._uid, self._namespace = client, uid, namespace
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
            return not (row.get(STATE_FIELD) or tombstone.get(OWNER_DELETED_FIELD))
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
            self._units[segment] = self._outputs(*self._unit_rows(segment))
        return self._units[segment]

    def _unit_rows(self, segment: str) -> list[Mapping[str, Any]]:
        """The job and the result of a unit."""
        tables = ('jobs', 'results')
        refs = [self._client.collection(f'{self._namespace}_{table}').document(segment) for table in tables]
        return [ref.get().to_dict() or {} for ref in refs]

    def unit_gone(self, segment: str) -> bool:
        """Whether nothing of a unit is stored but the mark of its erasure."""
        job, result = self._unit_rows(segment)
        if job or (result and result.get('projection_state') != 'erased'):
            return False
        return not queries.segment_artifacts(self._client, self._namespace, segment, None)

    def fed_by(self, intake: Mapping[str, Any]) -> frozenset[str]:
        """The conversations an upload fed, as far as its rows still tell."""
        return self._outputs(intake).union(*(self._unit(segment) for segment in intake.get('segment_ids') or ()))

    def erased(self, cid: str) -> bool:
        """Whether the owner's deletion erased the words of this very recording, not of one it was merged into."""
        return bool(self._row(cid).get(STATE_FIELD))

    def emptied(self, intake: Mapping[str, Any]) -> list[str]:
        """The members of this purge whose words are erased and which the upload fed; all of them if none is named."""
        emptied = set(filter(self.erased, self._members))
        return sorted(emptied & self.fed_by(intake) or emptied) if emptied else []

    def keep(self, owners: Iterable[str], data: Mapping[str, Any], *segments: str | None) -> bool:
        """Whether a row that matched ``owners`` (members of this purge), or a unit it names, has to stay."""
        if not all(self._row(owner).get('recording') is True for owner in owners):
            return False
        outputs = self._outputs(data).union(*(self._unit(segment) for segment in segments if segment))
        for cid in outputs:
            if cid not in self._needed:
                self._needed[cid] = self._living(cid)
        return any(self._needed[cid] for cid in outputs)

    def keep_unit(self, owner: str, data: Mapping[str, Any], segment: str) -> bool:
        """``keep`` for a job or a result. The emptied recording gets a link to a unit that stays."""
        stays = self.keep([owner], data, segment)
        if stays and self.erased(owner):
            entry = link(Outcome.KEPT_OTHER_CONVERSATION, unit=segment, namespace=self._namespace)
            change_links(self._client, self._uid, owner, add=[entry])
        return stays
