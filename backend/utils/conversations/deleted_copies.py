"""Leave a second copy of words the owner deleted out of an export.

One phone can hold the same speech in two recordings, for example live and synced later. The owner's deletion marks
one of them. The builder hides the copy from the conversations. An export writes the stored recordings, so it asks
here, by the builder's rules: ``same_speech.repeats`` for a line, ``sync_repeats.hide`` for a device-sync line.

Where the deleted words are no longer stored there is nothing to compare. Then every line that the same phone
recorded at that time is a copy. A deleted part that cannot be read hides every line of its time, and the export is
marked incomplete. A line that a living conversation shows always stays.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from google.api_core.exceptions import GoogleAPICallError, RetryError

from database import deleted_parts
from database.conversation_disclosure import Disclosure, project_intervals
from database.transcript_pointer import TranscriptPointerError
from utils.conversations.v3 import same_speech, sync_repeats
from utils.other.portability_read import PortabilityReadVerificationError

UNREADABLE = (
    GoogleAPICallError,
    RetryError,
    OSError,
    KeyError,
    TypeError,
    ValueError,
    TranscriptPointerError,
    PortabilityReadVerificationError,
)
# Deleted parts are built from the times of their lines. This only absorbs how those times are rounded.
EDGE = timedelta(seconds=1)
Window = tuple[datetime, datetime]


def _key(segment: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(segment.get(field) for field in ('id', 'start', 'end', 'text'))


def _meets(start: datetime, end: datetime, windows: list[Window]) -> bool:
    return any(start < right and end > left for left, right in windows)


class DeletedCopies:
    """One export of one person."""

    def __init__(self, uid: str, client: Any):
        self._uid, self._client = uid, client
        self._marked: list[dict[str, Any]] | None = None
        self._lines: dict[str, list[deleted_parts.Line] | None] = {}

    def _deleted(self) -> list[dict[str, Any]]:
        if self._marked is None:
            self._marked = deleted_parts.recordings(self._uid, firestore_client=self._client)
        return self._marked

    def _stored(self, rid: str) -> list[deleted_parts.Line] | None:
        if rid not in self._lines:
            try:
                self._lines[rid] = deleted_parts.stored(self._uid, rid, firestore_client=self._client)[1]
            except UNREADABLE:
                self._lines[rid] = None
        return self._lines[rid]

    def _copies(self, recording: Mapping[str, Any], own: list[deleted_parts.Line]) -> tuple[dict[Any, str], bool]:
        """What remains of each line that repeats deleted speech, and whether a deleted part could not be read."""
        first, last = min(start for start, _, _ in own), max(end for _, end, _ in own)
        words: list[tuple[str, datetime, datetime]] = []
        covering: list[sync_repeats.Cover] = []
        blind: list[Window] = []
        incomplete = False
        for neighbour in self._deleted():
            windows = [(span['start'], span['end']) for span in neighbour['deleted_spans']]
            near = [
                w for w in windows if first - same_speech.START_REACH < w[1] and w[0] < last + same_speech.START_REACH
            ]
            if neighbour['id'] == recording['id'] or not near:
                continue
            stored = self._stored(neighbour['id'])
            if stored is None:
                incomplete = incomplete or any(_meets(start, end, near) for start, end, _ in own)
                blind.extend(near)
                continue
            for start, end, segment in stored:
                if _meets(start, end, near):
                    text = str(segment['text']).strip()
                    words.append((same_speech.normalized(text), start, end))
                    if sync_repeats.covers(segment, neighbour):
                        covering.append(sync_repeats.Cover(start, end, text))
            device = recording.get('client_device_id')
            if device and device == neighbour.get('client_device_id'):
                blind.extend(
                    (left, right)
                    for left, right in near
                    if not any(left - EDGE <= start and end <= right + EDGE for start, end, _ in stored)
                )
        remains: dict[Any, str] = {}
        rest, spent = [], []
        for start, end, segment in own:
            text = str(segment['text']).strip()
            line = {'start': start, 'end': end, 'text': text, 'segment': segment, 'conversation_id': recording['id']}
            if _meets(start, end, blind) or any(
                abs(start - old_start) <= same_speech.START_REACH
                and same_speech.repeats(same_speech.normalized(text), start, end, old, old_start, old_end)
                for old, old_start, old_end in words
            ):
                remains[_key(segment)] = ''
                if sync_repeats.is_sync(segment, recording):
                    spent.append(line)
            else:
                rest.append(line)
        rest.sort(key=lambda line: line['start'])  # ``hide`` answers in this order.
        if covering and sync_repeats.enabled():
            known = {recording['id']: recording}
            for line, shown in zip(rest, sync_repeats.hide(rest, covering, spent=spent, recordings=known)):
                if shown.get(sync_repeats.HIDDEN) or shown['text'] != line['text']:
                    remains[_key(line['segment'])] = '' if shown.get(sync_repeats.HIDDEN) else shown['text']
        return remains, incomplete

    def _shown(self, recording: Mapping[str, Any]) -> tuple[set[Any], bool]:
        """The lines that a living conversation of this recording shows as they are stored."""
        shown: set[Any] = set()
        incomplete = False
        for cid in {claim['conversation_id'] for claim in recording.get('claims') or ()}:
            try:
                row, stored = deleted_parts.stored(self._uid, cid, firestore_client=self._client)
            except UNREADABLE:
                incomplete = True
                continue
            if row and not row.get('deleted'):
                shown.update((segment.get('id'), segment['text']) for _, _, segment in stored if segment.get('id'))
        return shown, incomplete

    def leave_out(self, recording: dict[str, Any], visible: Disclosure) -> Disclosure:
        """``visible`` (what may be disclosed of a decoded recording) without its copies of deleted words."""
        if visible.row is None:
            return visible
        try:
            own = deleted_parts.lines(recording, recording.get('transcript_segments') or ())
        except UNREADABLE:
            return Disclosure(None, True)
        if not own:
            return visible
        try:
            remains, incomplete = self._copies(recording, own)
        except UNREADABLE:
            # The deleted parts themselves are unknown, so any line may repeat one.
            remains, incomplete = {_key(segment): '' for _, _, segment in own}, True
        if not remains:
            return visible
        shown, unread = self._shown(recording)
        remains = {key: text for key, text in remains.items() if (key[0], key[3]) not in shown}
        if not remains:
            return visible
        kept = []
        for segment in visible.row['transcript_segments']:
            text = remains.get(_key(segment), segment.get('text'))
            if text:
                kept.append({**segment, 'text': text})
        row = project_intervals({**recording, 'transcript_segments': kept}, [])
        return Disclosure(row.row, visible.incomplete or row.incomplete or incomplete or unread)
