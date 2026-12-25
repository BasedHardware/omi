"""Which batch units of a deleted recording another conversation still needs.

One uploaded unit can hold speech of several recordings, and its rows list all of them. The purge of one recording
leaves such a unit whole while another of them is living. A lookup that fails raises, so the purge stays owed. A
conversation that is no raw recording is purged as before: this never answers for it.

A conversation without a row is unneeded only if its owner deleted it. A merge removes rows too, so otherwise nobody
knows, and the unit stays. The one exception is the id a unit gets from its capture time, before anyone knows whose
speech it holds: once ``conversation_ids`` names where the speech went, that id is no conversation unless a row or a
deletion record has it.

A unit whose speech has no place yet stays as well. Without ``conversation_ids`` it goes only if it was sent for
the deleted recording itself: its kind is ``conversation`` and its target is that recording.
"""

from typing import Any, Iterable, Mapping

from database import batch_pipeline_privacy_queries as queries
from database.batch_kept_files import EMPTIED, STATE_FIELD, change_links, link
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.conversation_tombstones import OWNER_DELETED_FIELD
from utils.observability.recording_text_reasons import OriginalOutcome as Outcome

MAX_REDIRECTS = 16
# What the projector says about a part whose speech needs no conversation of its own.
SETTLED = frozenset({'superseded', 'source_deleted'})


def capture_ids(data: Mapping[str, Any]) -> set[Any]:
    """The ids a row got before its speech had a conversation. One made from the capture time names nobody."""
    ids = {data.get('conversation_id'), (data.get('item') or {}).get('conversation_id')}
    binding = data.get('projection_binding') or {}
    if binding and 'capture_at' in data:
        from utils.sync.capture import chunk_identity

        ids.add(
            chunk_identity(
                binding['owner_id'],
                binding.get('source', 'omi'),
                binding.get('client_device_id'),
                binding.get('is_locked', False),
                data['capture_at'],
            )
        )
    return ids - {None}


def destinations(data: Mapping[str, Any]) -> set[Any]:
    """Where a job or a result says that its speech went."""
    receipts = (data.get('projection') or {}, *(data.get('projection_parts') or {}).values())
    outputs = (output for receipt in receipts for output in receipt.get('size_rollover_outputs') or ())
    ids = {*(data.get('conversation_ids') or ()), *(row.get('conversation_id') for row in (*receipts, *outputs))}
    return ids - {None}


def sources(data: Mapping[str, Any]) -> set[Any]:
    """The conversations a row was sent for, or takes its speech from."""
    entries = data.get('entries')
    ids = {
        (data.get('projection_binding') or {}).get('target_conversation_id'),
        *(data.get('source_conversation_ids') or ()),
        *((data.get('source_alias_fallback') or {}).get('prior_dependencies') or ()),
        *(entry.get('conversation_id') for entry in (entries if isinstance(entries, list) else ()) if entry),
    }
    for sent in (data, data.get('item') or {}):
        ids |= {sent.get('source_conversation_id'), sent.get('capture_source_conversation_id')}
    return ids - {None}


def named_conversations(data: Mapping[str, Any]) -> set[Any]:
    """Every conversation a batch row names, in whatever field."""
    return capture_ids(data) | destinations(data) | sources(data)


class SharedUnits:
    def __init__(self, client: Any, uid: str, namespace: str, members: Iterable[str]):
        self._client, self._uid, self._namespace = client, uid, namespace
        self._user = client.collection('users').document(uid)
        self._members = frozenset(members)
        self._rows: dict[str, Mapping[str, Any]] = {}
        self._records: dict[str, Mapping[str, Any]] = {}
        self._needed: dict[str, Outcome | None] = {}
        self._units: dict[str, list[Mapping[str, Any]]] = {}

    def again(self) -> 'SharedUnits':
        """The same question with nothing remembered, for the moment just before an erase."""
        return SharedUnits(self._client, self._uid, self._namespace, self._members)

    def _row(self, cid: str) -> Mapping[str, Any]:
        if cid not in self._rows:
            snapshot = self._user.collection('conversations').document(cid).get()
            self._rows[cid] = {**(snapshot.to_dict() or {}), 'exists': True} if snapshot.exists else {}
        return self._rows[cid]

    def _record(self, cid: str) -> Mapping[str, Any]:
        """The record of a deletion, whoever deleted."""
        if cid not in self._records:
            snapshot = self._user.collection(TOMBSTONES).document(cid).get()
            self._records[cid] = {**(snapshot.to_dict() or {}), 'exists': True} if snapshot.exists else {}
        return self._records[cid]

    def _need(self, cid: str) -> Outcome | None:
        """Why the words of ``cid`` have to stay: a reader, no owner who deleted them, or no trace of either."""
        seen: set[str] = set()
        while cid not in self._members:
            row = self._row(cid)
            if cid in seen or len(seen) >= MAX_REDIRECTS:
                raise ValueError('merge redirects do not end')
            seen.add(cid)
            if target := row.get('sync_merged_into'):
                cid = target
                continue
            if row and not row.get('deleted'):
                return Outcome.KEPT_OTHER_CONVERSATION
            if row.get(STATE_FIELD) in EMPTIED or self._record(cid).get(OWNER_DELETED_FIELD):
                return None
            return Outcome.KEPT_OTHER_CONVERSATION if row else Outcome.KEPT_UNPROVEN
        return None

    def _outputs(self, *rows: Mapping[str, Any]) -> frozenset[str]:
        ids: set[Any] = set()
        captured: set[Any] = set()
        spoken: set[Any] = set()  # Named by a job or a result as a place where its speech went or came from.
        for row in rows:
            first = capture_ids(row)
            ids |= named_conversations(row)
            # An artifact is registered before the speech has a conversation, so its list proves no place.
            if first:
                spoken |= destinations(row)
                if row.get('conversation_ids'):
                    captured |= first
            spoken |= sources(row)
        captured -= spoken | self._members
        named = {cid for cid in ids if isinstance(cid, str) and cid and '/' not in cid}
        return frozenset(cid for cid in named if cid not in captured or self._row(cid) or self._record(cid))

    def unit(self, segment: str) -> list[Mapping[str, Any]]:
        if segment not in self._units:
            self._units[segment] = self._unit_rows(segment)
        return self._units[segment]

    def _unit_rows(self, segment: str) -> list[Mapping[str, Any]]:
        """The job and the result of a unit."""
        tables = ('jobs', 'results')
        refs = [self._client.collection(f'{self._namespace}_{table}').document(segment) for table in tables]
        return [ref.get().to_dict() or {} for ref in refs]

    def _attached(self, segment: str) -> list[Mapping[str, Any]]:
        """The artifacts of a unit and the uploads that brought it."""
        found = (
            *queries.segment_artifacts(self._client, self._namespace, segment, None),
            *queries.segment_intakes(self._client, self._namespace, segment),
        )
        return [snapshot.to_dict() or {} for snapshot in found]

    def _unplaced(self, segment: str) -> bool:
        """Whether speech of a unit may still go to a conversation that nothing names yet."""
        job, result = self.unit(segment)
        if not job and result.get('projection_state') == 'erased':
            return False
        parts = (result.get('projection_parts') or {}).values()
        receipts = [*parts, *([result['projection']] if result.get('projection') and not parts else [])]
        held = any(
            part.get('state') == 'quarantined'
            or not (part.get('conversation_id') or part.get('disposition') in SETTLED)
            for part in receipts
        )
        if held or len(parts) < (result.get('projection_part_count') or 0):
            return True
        placed = job.get('conversation_ids') or result.get('conversation_ids')
        if placed and result.get('projection_state') not in ('pending', 'quarantine_held'):
            return False
        target = (job.get('projection_binding') or {}).get('target_conversation_id')
        return job.get('unit_kind', 'conversation') != 'conversation' or target not in self._members

    def unit_gone(self, segment: str) -> bool:
        """Whether nothing of a unit is stored but the mark of its erasure."""
        job, result = self._unit_rows(segment)
        if job or (result and result.get('projection_state') != 'erased'):
            return False
        return not queries.segment_artifacts(self._client, self._namespace, segment, None)

    def fed_by(self, intake: Mapping[str, Any]) -> frozenset[str]:
        """The conversations an upload fed, as far as its rows still tell."""
        units = (row for segment in intake.get('segment_ids') or () for row in self.unit(segment))
        return self._outputs(intake, *units)

    def erased(self, cid: str) -> bool:
        """Whether the owner's deletion erased the words of this very recording, not of one it was merged into."""
        return self._row(cid).get(STATE_FIELD) in EMPTIED

    def emptied(self, intake: Mapping[str, Any]) -> list[str]:
        """The members of this purge whose words are erased and which the upload fed; all of them if none is named."""
        emptied = set(filter(self.erased, self._members))
        return sorted(emptied & self.fed_by(intake) or emptied) if emptied else []

    def reason(self, owners: Iterable[str], data: Mapping[str, Any], *segments: str | None) -> Outcome | None:
        """Why a row that matched ``owners`` (members of this purge), or a unit it names, has to stay."""
        if not all(map(self.is_recording, owners)):
            return None
        units = [segment for segment in segments if segment]
        rows = (row for segment in units for row in (*self.unit(segment), *self._attached(segment)))
        outputs = self._outputs(data, *rows)
        for cid in outputs:
            if cid not in self._needed:
                self._needed[cid] = self._need(cid)
        reasons = {self._needed[cid] for cid in outputs} - {None}
        if any(map(self._unplaced, units)):
            reasons.add(Outcome.KEPT_UNPROVEN)
        return (
            Outcome.KEPT_OTHER_CONVERSATION if Outcome.KEPT_OTHER_CONVERSATION in reasons else next(iter(reasons), None)
        )

    def is_recording(self, cid: str) -> bool:
        return self._row(cid).get('recording') is True

    def keep(self, owners: Iterable[str], data: Mapping[str, Any], *segments: str | None) -> bool:
        return self.reason(owners, data, *segments) is not None

    def keep_unit(self, owner: str, data: Mapping[str, Any], segment: str) -> bool:
        """``keep`` for a job or a result. The emptied recording gets a link to a unit that stays."""
        reason = self.reason([owner], data, segment)
        if reason and self.erased(owner):
            entry = link(reason, unit=segment, namespace=self._namespace)
            change_links(self._client, self._uid, owner, add=[entry])
        return reason is not None
