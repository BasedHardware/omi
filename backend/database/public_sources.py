"""Whether everything behind an answer that anyone can open can still be shown."""

import re
from collections.abc import Iterable

from database.conversation_markers import BATCH_READ_SECONDS, ConversationMarkersUnavailable, deleted_ids
from database.firestore_retry import FIRESTORE_NO_RETRY
from models.pre_pairing_quarantine import OPENED_FIELD, PAIRING_READ_FIELDS

# As in archive_links.resolve. What lies further away can't be shown.
_MOST_STEPS = 32
# What was merged into a conversation, by sync and by hand.
_MERGED_IN = (
    ('sync_merged_from',),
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
    *('.'.join(path) for path in (*_MERGED_IN, _RECORDINGS)),
    *PAIRING_READ_FIELDS,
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


def names_a_document(key: str) -> bool:
    """Firestore refuses to look up any other id, so it names no conversation."""
    refused = re.fullmatch(r'\.\.?|__.*__|.*[/\ud800-\udfff].*', key, re.S)
    return not refused and 0 < len(key.encode()) <= 1500


def _listed(row: dict, path: tuple[str, ...]) -> list[str]:
    value = row
    for name in path:
        value = value.get(name) if isinstance(value, dict) else None
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(key, str) and names_a_document(key) for key in value):
        raise _Hidden  # it names something nobody can look up
    return value


def _merged_into(row: dict) -> str | None:
    into = row.get('sync_merged_into')
    if into and not (isinstance(into, str) and names_a_document(into)):
        raise _Hidden
    return into or None


class _Behind:
    """The rows and deletion markers of some conversations, and of all that was merged into or from them."""

    def __init__(self, uid: str, ids: set[str], *, client):
        self.uid, self.client = uid, client
        self.user = client.collection('users').document(uid)
        self.rows: dict[str, dict | None] = {}
        self.marked: set[str] = set()
        self.donors: dict[str, set[str]] = {}
        self.recordings: set[str] = set()
        self.anchors: dict = {}
        for _step in range(_MOST_STEPS):
            if not ids:
                break
            self.marked |= deleted_ids(uid, ids, client=client)
            found = self._read('conversations', ids, _FIELDS)
            self.rows |= found
            ids = set().union(*(self._linked(key, row) for key, row in found.items() if row is not None))
            ids -= self.rows.keys()
        if ids:
            raise _Hidden
        # A merge names the conversation that holds the words now in the marker of its source. The owner's names none.
        merged_away = self.marked.intersection(set().union(*self.donors.values()))
        self.moved = {
            key: (row or {}).get('sync_merged_into')
            for key, row in self._read('deleted_conversations', merged_away, ['sync_merged_into']).items()
        }

    def _read(self, collection: str, ids: Iterable[str], fields: list[str]) -> dict[str, dict | None]:
        keys, rows = sorted(ids), {}
        for start in range(0, len(keys), 100):
            batch = keys[start : start + 100]
            refs = [self.user.collection(collection).document(key) for key in batch]
            docs = self.client.get_all(refs, field_paths=fields, timeout=BATCH_READ_SECONDS, retry=FIRESTORE_NO_RETRY)
            rows |= {doc.id: (doc.to_dict() or {}) if doc.exists else None for doc in docs}
        if rows.keys() != set(keys):
            # An answer that leaves one out does not say that it is there.
            raise ConversationMarkersUnavailable('Conversation visibility unavailable')
        return rows

    def _linked(self, key: str, row: dict) -> set[str]:
        """The other conversations to look at because of this row. Raises if the row itself can't be shown."""
        from utils.conversations.media_disclosure import READ_ERRORS, pairing_allows

        if row.get('id') not in (None, key) or row.get('owner_uid') not in (None, self.uid):
            raise _Hidden
        try:
            allowed = pairing_allows(self.uid, row, firestore_client=self.client, strict=True, anchors=self.anchors)
        except READ_ERRORS as exc:
            raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
        if not allowed or any(row.get(field) for field in _ERASED):
            raise _Hidden
        self.donors[key] = {donor for path in _MERGED_IN for donor in _listed(row, path)} - {key}
        recordings = set(_listed(row, _RECORDINGS))
        self.recordings |= recordings
        return {into for into in [_merged_into(row)] if into} | self.donors[key] | recordings

    def ends_live(self, key: str, *, may_be_missing: bool) -> bool:
        """Whether the words are in a live conversation, here or where merges took them."""
        seen: set[str] = set()
        while key not in seen:
            row = self.rows[key]
            if key in self.marked:
                return False
            if row is None:
                return may_be_missing and not seen
            seen.add(key)
            into = _merged_into(row)
            if not into:
                return not row.get('deleted')
            key = into
        return False

    def merged_in(self, donor: str, holder: str) -> bool:
        """Whether a merge, and not the owner, removed what ``holder`` was made from."""
        family, seen, key = {holder, *self.donors[holder]}, set(), donor
        while key not in seen and key != holder:
            seen.add(key)
            if key in self.marked:
                return self.moved.get(key) in family - {key}
            row = self.rows[key]
            if row is None:
                return key in family  # a merge by hand removes its sources and leaves no marker
            into = _merged_into(row)
            if not into:
                return key in family and not row.get('deleted')
            key = into
        return key == holder


def any_hidden(uid: str, named: set[str], mentioned: set[str], *, client) -> bool:
    """Whether a conversation behind a public answer, or anything it was made from, is gone or untrusted.

    An id a tool call only ``mentioned`` may not be a conversation, so its missing row proves nothing.
    """
    try:
        behind = _Behind(uid, named | mentioned, client=client)
        return not (
            all(behind.ends_live(key, may_be_missing=key not in named) for key in named | mentioned)
            and all(behind.ends_live(key, may_be_missing=True) for key in behind.recordings)
            and all(behind.merged_in(donor, key) for key, donors in behind.donors.items() for donor in donors)
        )
    except _Hidden:
        return True
