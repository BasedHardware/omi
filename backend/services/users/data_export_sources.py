"""What a deletion does to rows that came from a conversation, following what the app shows afterwards."""

import json
import re
from typing import Any, Collection, Iterable, Iterator, Mapping

from database.conversation_disclosure import withdrawn
from utils.speakers.person_pool import HELD_KEY

Row = Mapping[str, Any]

HIDDEN = '$source_hidden'
# An id or a path to it. Prose is not one, and neither is JSON text, which is read as JSON.
_ID = re.compile(r'(?!http)[^\s"]+')
# Chat blocks, by type, and their field that copies what the model read. The apps hide these steps once there is an
# answer, and a long copy is cut, often before the id of its source.
_WORKING_COPIES = {'toolCall': 'output', 'thinking': 'text'}
# An answer without text gets one from the Mac app, with a line for each block (content-block-fallback.ts).
_BLOCK_LINES = {
    'toolCall': ('Tool', 'name'),
    'thinking': ('Thinking', 'text'),
    'captureLink': ('Capture', 'summary'),
    'conversationLink': ('Meeting notes ready', 'summary'),
    'citation': ('Source', 'title', 'preview'),
}
# A person's voice samples with their transcripts. The first three are parallel: only the last sample names its source.
_VOICE_SAMPLES = (
    'speech_samples',
    'speech_sample_transcripts',
    'speech_sample_source',
    'person_voice_base',
    'person_voice_confirmations',
)


def _attributed_voice(row: Row) -> bool:
    """A legacy source names only the last clip. A pool must account for every parallel entry."""

    def attributed(source: Any) -> bool:
        cid = source.get('conversation_id') if isinstance(source, Mapping) else None
        return isinstance(cid, str) and bool(cid.strip())

    samples = row.get('speech_samples') or []
    transcripts = row.get('speech_sample_transcripts') or []
    base = row.get('person_voice_base') or {}
    entries = row.get('person_voice_confirmations') or []
    if not isinstance(base, Mapping) or not all(isinstance(v, list) for v in (entries, samples, transcripts)):
        return False
    if not base and not entries:
        return max(len(samples), len(transcripts)) <= 1 and attributed(row.get('speech_sample_source'))
    paths = base.get('samples') or []
    texts = base.get('transcripts') or []
    if not isinstance(paths, list) or not isinstance(texts, list):
        return False
    if base and (max(len(paths), len(texts)) > 1 or not attributed(base.get('source'))):
        return False
    if any(not isinstance(e, Mapping) or not attributed(e.get('source')) for e in entries):
        return False
    return (not samples or samples == paths + [e.get('sample_path') for e in entries]) and (
        not transcripts or transcripts == texts + [e.get('transcript') for e in entries]
    )


def _names(value: Any) -> set[str]:
    """The ids one stored scalar can name, such as ``conversations/<id>#<line>`` or ``conversation:<id>:item``."""
    return set(re.split(r'[/#:]', value)) if isinstance(value, str) and _ID.fullmatch(value) else set()


def _parsed(value: Any) -> Any:
    """A chat message keeps its metadata as JSON text."""
    if isinstance(value, str) and value.lstrip().startswith('{'):
        try:
            return json.loads(value)
        except (ValueError, RecursionError):
            pass
    return value


def _parts(value: Any) -> Iterator[Any]:
    """A value and everything in it, at any depth."""
    pending = [value]
    while pending:
        item = _parsed(pending.pop())
        yield item
        if isinstance(item, Mapping):
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)


def ids(value: Any) -> set[str]:
    """Every id a row names in a value. Ids are unique, so there is no list of link fields to keep current."""
    return {name for part in _parts(value) for name in _names(part)}


def _is_made_from_blocks(message: Row) -> bool:
    text = f"\n{message.get('text')}"
    for part in _parts(message):
        if isinstance(part, Mapping) and (line := _BLOCK_LINES.get(str(part.get('type')))):
            label, *fields = line
            details = dict.fromkeys(str(part.get(field) or '').strip() for field in fields)
            # The start is enough: a long text is cut.
            detail = ' - '.join(filter(None, details))[:100]
            if detail and f'\n{label} - {detail}' in text:
                return True
    return False


class ExportSources:
    """What the user deleted, and what the file does or does not carry complete."""

    def __init__(self) -> None:
        self._removed: set[str] = set()
        # Lost a part to a deletion, unlike the rows the file shortens or hides for any other reason.
        self._cut: set[str] = set()
        self._unquotable: set[str] = set()
        self._hidden: set[str] = set()
        # Everything whose text is in the file complete. Memories, tasks and people join as they are written.
        self._whole: set[str] = set()
        self._merged: dict[str, str] = {}
        self._claimed: dict[str, set[str]] = {}
        self._shortened: dict[str, list[Any]] = {}
        self._removed_memories: set[str] = set()

    def observe(self, row: Row) -> None:
        """Note what one stored conversation or recording says about deletions, before anything is left out."""
        cid, target, claims = row.get('id'), row.get('sync_merged_into'), row.get('claims')
        if not isinstance(cid, str):
            return
        if withdrawn(row):
            self._removed.add(cid)
        elif row.get('deleted') and isinstance(target, str):
            self._merged[cid] = target
        if row.get('deleted_spans') or row.get('send_blocked_spans'):
            self._cut.add(cid)
        for claim in claims if isinstance(claims, list) else ():
            if isinstance(claim, Mapping) and isinstance(claimant := claim.get('conversation_id'), str):
                self._claimed.setdefault(claimant, set()).add(cid)

    def shortened(self, row: Row) -> None:
        recordings = row.get('v3_recording_ids')
        self._shortened[str(row.get('id'))] = recordings if isinstance(recordings, list) else []

    def settle(self, markers: Iterable[str], hidden: Collection[str], whole: Collection[str]) -> None:
        """Every conversation has been read. ``markers`` is the app's own list of the ones the user deleted."""
        self._removed.update(markers)
        self._whole.update(whole)
        self._hidden.update(hidden)
        for cid in self._removed:
            self._cut.update(self._claimed.get(cid, ()))
        # A merge marks its donor deleted too, but the donor's words live on in the conversation that took it in.
        self._removed.update([cid for cid in self._merged if not self._removed.isdisjoint(self._path(cid))])
        lost = self._removed | self._cut
        for cid, recordings in self._shortened.items():
            if any(not lost.isdisjoint(self._path(rid)) for rid in recordings):
                self._cut.add(cid)
        for cid in self._merged:
            survivor = self._path(cid)[-1]
            if survivor in self._cut:
                self._cut.add(cid)
            elif survivor in self._whole:
                self._whole.add(cid)
                self._hidden.discard(cid)
        self._hidden -= self._removed
        self._unquotable = self._removed | self._cut

    def _path(self, cid: Any) -> list[str]:
        path = [str(cid)]
        while (target := self._merged.get(path[-1])) is not None and target not in path:
            path.append(target)
        return path

    def memories(self, rows: Iterable[Row]) -> Iterator[Row]:
        """Leave out memories made from a removed conversation, and remember which, for the rows that repeat them."""
        for row in rows:
            named = ids(row)
            if named.isdisjoint(self._removed):
                yield self._written(row, named)
            else:
                self._removed_memories.add(str(row.get('id')))

    def memory_states(self, rows: Iterable[Row]) -> Iterator[Row]:
        """The stored memories. This also finds deleted ones that ``memories`` never saw, but history still repeats.

        An edited memory is the user's own text and stays, though it names the memory it replaced.
        """
        for row in rows:
            named = ids(row)
            if row.get('status') == 'tombstoned' or not named.isdisjoint(self._removed):
                self._removed_memories.add(str(row.get('id')))
            else:
                yield self._cleaned(row, named)

    def kept(self, rows: Iterable[Row]) -> Iterator[Row]:
        """Leave out rows the app hides or erases with their conversation, or with a memory made from it."""
        for row in rows:
            named = ids(row)
            if named.isdisjoint(self._removed) and named.isdisjoint(self._removed_memories):
                yield self._cleaned(row, named)

    def proved(self, rows: Iterable[Row], items: str) -> Iterator[Row]:
        """Keep text only when everything it was made from is in the file: each entry of ``items``, or the row."""
        for row in rows:
            if items:
                entries = row.get(items)
                entries = [item for item in entries if isinstance(item, Mapping)] if isinstance(entries, list) else []
                yield {**row, items: [item for item in entries if self._is_whole(item.get('evidence'))]}
            elif self._is_whole([row.get('memory_id')]):
                yield row

    def tasks(self, rows: Iterable[Row]) -> Iterator[Row]:
        """The app hides a task with the conversation it was made in, and keeps one that only mentions it."""
        for row in rows:
            if _names(row.get('conversation_id')).isdisjoint(self._removed):
                yield self._written(row, ids(row))

    def unlinked(self, rows: Iterable[Row]) -> Iterator[Row]:
        """Keep rows the app still shows, without the link to a removed conversation and the quote it carries."""
        for row in rows:
            yield self._cleaned(row, ids(row))

    def messages(self, rows: Iterable[Row]) -> Iterator[Row]:
        """Chat stays as the app shows it. Once a conversation was deleted, the model's working copies stay out."""
        deleted = bool(self._unquotable)
        for row in rows:
            named = ids(row)
            if deleted and _is_made_from_blocks(row):
                row = {key: value for key, value in row.items() if key != 'text'}
            yield self._cleaned(row, named, always=deleted)

    def people(self, rows: Iterable[Row]) -> Iterator[Row]:
        """A voice sample and its transcript are the words of the conversation they were taken from."""
        private = ('speaker_embedding', 'speaker_embedding_model_version', HELD_KEY)
        for person in rows:
            row = {key: value for key, value in person.items() if key not in private}
            named = ids(row)
            if not _attributed_voice(row) or any(
                not self._unquotable.isdisjoint(ids(row.get(field))) for field in _VOICE_SAMPLES
            ):
                for field in _VOICE_SAMPLES:
                    row.pop(field, None)
            else:
                # The pool also stores the individual vectors used to compute the aggregate.
                if base := row.get('person_voice_base'):
                    row['person_voice_base'] = {k: v for k, v in base.items() if k != 'embedding'}
                if entries := row.get('person_voice_confirmations'):
                    row['person_voice_confirmations'] = [
                        {k: v for k, v in entry.items() if k != 'embedding'} for entry in entries
                    ]
            self._whole.add(str(row.get('id')))
            yield self._cleaned(row, named)

    def _written(self, row: Row, named: set[str]) -> Row:
        if named.isdisjoint(self._removed) and named.isdisjoint(self._hidden):
            self._whole.add(str(row.get('id')))
        return self._cleaned(row, named)

    def _is_whole(self, evidence: Any) -> bool:
        return (
            isinstance(evidence, (list, tuple))
            and bool(evidence)
            and all(not self._whole.isdisjoint(_names(source)) for source in evidence)
        )

    def _cleaned(self, row: Row, named: set[str], always: bool = False) -> Row:
        result = row
        if always or not named.isdisjoint(self._unquotable):
            result = {}
            for key, value in row.items():
                if self._is_link(value) or key == 'quote_refs':
                    continue
                try:
                    result[key] = self._without_links(value)
                except RecursionError:  # one damaged field must not deny the whole export
                    result['$undecodable'] = True
        return result if named.isdisjoint(self._hidden) else {**result, HIDDEN: True}

    def _without_links(self, value: Any) -> Any:
        parsed = _parsed(value)
        if isinstance(parsed, Mapping):
            copy = _WORKING_COPIES.get(str(parsed.get('type')))
            cleaned: Any = {
                key: self._without_links(item)
                for key, item in parsed.items()
                if key != copy and not self._is_link(item)
            }
        elif isinstance(parsed, (list, tuple)):
            cleaned = [self._without_links(item) for item in parsed if not self._is_link(item)]
        else:
            return value
        return cleaned if parsed is value else value if cleaned == parsed else json.dumps(cleaned)

    def _is_link(self, item: Any) -> bool:
        """An id of a removed conversation, or a reference: an object that holds such an id, with its quote.

        A cut conversation keeps its id, but a quote from it could come from the part that was deleted.
        """
        if isinstance(item, Mapping):
            return item.get('type') != 'editReceipt' and any(
                not self._unquotable.isdisjoint(_names(value)) for value in item.values()
            )
        return not self._removed.isdisjoint(_names(item))
