"""Whether everything behind an answer that anyone can open can still be shown."""

from collections.abc import Callable, Iterable, Iterator

from google.api_core.exceptions import GoogleAPICallError, RetryError
from google.cloud.firestore_v1 import FieldFilter

from database.conversation_markers import (
    BATCH_READ_SECONDS,
    MERGE_FIELDS,
    ConversationMarkersUnavailable,
    MarkerReadUnavailable,
    UnclearMerge,
    as_deleted,
    merge_is_unclear,
    names_a_document,
)
from database.firestore_retry import FIRESTORE_NO_RETRY
from models.pre_pairing_quarantine import (
    OPENED_FIELD,
    PAIRING_READ_FIELDS,
    is_pairing_pending,
    is_pre_pairing_quarantined,
)
from utils.observability import merge_markers

# As in archive_links.resolve. What lies further away can't be shown.
_MOST_STEPS = 32
# What was merged into a conversation, by sync and by hand.
_MERGED_BY_SYNC = ('sync_merged_from',)
_MERGED_BY_HAND = (
    ('external_data', 'merge_metadata', 'source_conversation_ids'),
    ('external_data', 'merge_metadata', 'earlier_source_ids'),
)
_RECORDINGS = ('v3_recording_ids',)
_ERASED = ('v3_audio_erased', 'v3_audio_purge_pending')
_FIELDS = [
    'id',
    'owner_uid',
    'deleted',
    'sync_merged_into',
    *_ERASED,
    *('.'.join(path) for path in (_MERGED_BY_SYNC, *_MERGED_BY_HAND, _RECORDINGS)),
    *PAIRING_READ_FIELDS,
    'pairing_pending',
    # What media_disclosure.pairing_allows reads of a recording from before the mark existed.
    'capture_time_trust',
    'v3_derived',
    'manual_end',
    'client_device_id',
    'device_key',
    'capture_device_key',
    'started_at',
    'finished_at',
    OPENED_FIELD,
]


class _Hidden(Exception):
    """One of the rows can't be shown, whatever the others say."""


def _unclear(why: str) -> UnclearMerge:
    merge_markers.UNCLEAR.labels(why=why).inc()
    return UnclearMerge('Conversation visibility unavailable')


def _listed(row: dict, path: tuple[str, ...]) -> list[str]:
    value = row
    for name in path:
        value = value.get(name) if isinstance(value, dict) else None
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(key, str) and names_a_document(key) for key in value):
        raise _Hidden  # it names something nobody can look up
    return value


class _Behind:
    """The rows and deletion markers of some conversations, and of all that was merged into or from them."""

    def __init__(
        self,
        uid: str,
        ids: set[str],
        *,
        client,
        known: dict[str, dict],
        allow: Callable[[int], float],
        for_owner: bool = False,
    ):
        self.uid, self.client, self.known, self.allow = uid, client, known, allow
        self.for_owner = for_owner
        self.user = client.collection('users').document(uid)
        self.rows: dict[str, dict | None] = {}
        self.markers: dict[str, dict | None] = {}
        self.donors: dict[str, set[str]] = {}
        self.by_hand: dict[str, set[str]] = {}
        self.recordings: set[str] = set()
        self.anchors = known.setdefault('anchors', {})
        links: dict[str, set[str]] = {}
        named = ids
        for _step in range(_MOST_STEPS):
            if not ids:
                break
            self.markers |= self._read('deleted_conversations', ids, MERGE_FIELDS)
            self.rows |= self._read('conversations', ids, _FIELDS)
            links |= {key: self._linked(key) for key in ids}
            ids = set().union(*(links[key] for key in ids)) - links.keys()
        if ids:
            raise _Hidden
        # Each one counts its own steps: a row that another one led to may still be too far from this one.
        for key in named:
            seen, ahead = {key}, {key}
            for _step in range(_MOST_STEPS):
                ahead = set().union(*(links[near] for near in ahead)) - seen
                seen |= ahead
            if ahead:
                raise _Hidden

    def _read(self, collection: str, ids: Iterable[str], fields: list[str]) -> dict[str, dict | None]:
        unreadable = MarkerReadUnavailable if collection == 'deleted_conversations' else ConversationMarkersUnavailable
        rows = self.known.setdefault(collection, {})
        keys = sorted(set(ids) - rows.keys())
        if collection == 'deleted_conversations' and len(keys) >= 10:
            on_record = self._on_record(keys)
            rows |= dict.fromkeys(set(keys) - set(on_record))
            keys = on_record
        for start in range(0, len(keys), 100):
            batch = keys[start : start + 100]
            refs = [self.user.collection(collection).document(key) for key in batch]
            seconds = self.allow(len(batch))
            try:
                docs = list(self.client.get_all(refs, field_paths=fields, timeout=seconds, retry=FIRESTORE_NO_RETRY))
            except (GoogleAPICallError, RetryError, TimeoutError) as exc:
                raise unreadable('Conversation visibility unavailable') from exc
            if sorted(doc.id for doc in docs) != batch:
                # An answer that leaves one out does not say that it is there.
                raise unreadable('Conversation visibility unavailable')
            found = {doc.id: (doc.to_dict() or {}) if doc.exists else None for doc in docs}
            if collection == 'deleted_conversations':
                found = {key: None if marker is None else as_deleted(marker) for key, marker in found.items()}
            rows |= found
        return {key: rows[key] for key in ids}

    def _on_record(self, keys: list[str]) -> list[str]:
        """Leaves out groups in which nothing has a deletion marker. A count tells that for 30 at the price of one."""
        markers = self.user.collection('deleted_conversations')
        left = []
        for start in range(0, len(keys), 30):
            group = keys[start : start + 30]
            named = FieldFilter('__name__', 'in', [markers.document(key) for key in group])
            seconds = self.allow(1)
            try:
                found = markers.where(filter=named).count().get(timeout=seconds, retry=FIRESTORE_NO_RETRY)
            except (GoogleAPICallError, RetryError, TimeoutError) as exc:
                raise MarkerReadUnavailable('Conversation visibility unavailable') from exc
            if found[0][0].value:
                left += group
        return left

    def _linked(self, key: str) -> set[str]:
        """The other conversations to look at because of this one. Raises if its row can't be shown."""
        from utils.conversations.media_disclosure import READ_ERRORS, pairing_allows

        merged_into, row = self._merged_into(key), self.rows[key]
        into: set[str] = {merged_into} if merged_into else set()
        if row is None:
            return into
        if row.get('id') not in (None, key):
            raise _Hidden
        if self.for_owner:
            if is_pre_pairing_quarantined(row):
                raise _Hidden
            return self._made_of(key, row) | into
        if row.get('owner_uid') not in (None, self.uid) or is_pairing_pending(row):
            raise _Hidden
        try:
            allowed = pairing_allows(self.uid, row, firestore_client=self.client, strict=True, anchors=self.anchors)
        except READ_ERRORS as exc:
            raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
        if not allowed or any(row.get(field) for field in _ERASED):
            raise _Hidden
        return self._made_of(key, row) | into

    def _made_of(self, key: str, row: dict) -> set[str]:
        self.by_hand[key] = {donor for path in _MERGED_BY_HAND for donor in _listed(row, path)} - {key}
        self.donors[key] = self.by_hand[key] | (set(_listed(row, _MERGED_BY_SYNC)) - {key})
        recordings = set(_listed(row, _RECORDINGS))
        self.recordings |= recordings
        return self.donors[key] | recordings

    def _merged_into(self, key: str) -> str | None:
        """Where a merge took the words. A marker decides over the row. The one of an owner's deletion names nothing.

        Nobody can say it if the marker is broken, or if the row names another place. That is no answer, not a no.
        """
        marker, redirect = self.markers[key], (self.rows[key] or {}).get('sync_merged_into')
        into = redirect if marker is None else marker.get('sync_merged_into')
        if marker is not None and merge_is_unclear(marker, key):
            raise _unclear('broken')
        if marker is not None and into and redirect and into != redirect:
            raise _unclear('two_places')
        if into and not (isinstance(into, str) and names_a_document(into)):
            raise _Hidden
        return into or None

    def _way(self, key: str) -> Iterator[str]:
        """The conversation and those its words went to. Raises where that has no end."""
        seen: set[str] = set()
        at: str | None = key
        while at:
            if at in seen and any(self.markers[step] is not None for step in seen):
                raise _unclear('circle')
            if at in seen or len(seen) == _MOST_STEPS:
                raise _Hidden
            seen.add(at)
            yield at
            at = self._merged_into(at)

    def ends_live(self, key: str, *, may_be_missing: bool) -> bool:
        """Whether the words are in a live conversation, here or where merges took them."""
        way = list(self._way(key))
        if any(self.markers[step] is not None for step in way):
            return False
        row = self.rows[way[-1]]
        if row is None:
            return may_be_missing and len(way) == 1
        return not row.get('deleted')

    def merged_in(self, donor: str, holder: str) -> bool:
        """Whether merges, and not the owner, removed what ``holder`` was made from."""
        end = donor
        for end in self._way(donor):
            if end == holder:
                return True
        if self.markers[end] is not None:
            return False
        row = self.rows[end]
        if row is None:
            # A merge by hand removes its sources and leaves no marker. A merge by sync keeps them.
            return end in self.by_hand[holder]
        return end in self.donors[holder] and not row.get('deleted')


def any_hidden(
    uid: str,
    named: set[str],
    mentioned: set[str],
    *,
    client,
    known: dict[str, dict] | None = None,
    allow: Callable[[int], float] = lambda _documents: BATCH_READ_SECONDS,
    for_owner: bool = False,
) -> bool:
    """Whether a conversation behind a public answer, or anything it was made from, is gone or untrusted.

    An id a tool call only ``mentioned`` may not be a conversation, so its missing row proves nothing. Recordings are
    named by the row of their conversation, which lists only stored ones: a missing one was removed.
    ``known`` keeps what was read for the next question about the same conversations. ``allow`` is asked before each
    read of that many documents: it answers how long the read may take, or raises.
    ``for_owner`` asks for the person themselves: only what is gone or marked is hidden from them, not what is unproven.
    """
    try:
        behind = _Behind(
            uid,
            named | mentioned,
            client=client,
            known={} if known is None else known,
            allow=allow,
            for_owner=for_owner,
        )
        named = named | behind.recordings
        return not (
            all(behind.ends_live(key, may_be_missing=key not in named) for key in named | mentioned)
            and all(behind.merged_in(donor, key) for key, donors in behind.donors.items() for donor in donors)
        )
    except _Hidden:
        return True
