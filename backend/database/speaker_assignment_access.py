"""Which conversation a speaker edit may touch, and what of a live recording it may give back.

In v3 a raw recording (``recording: true``) sits next to the cards people see. It can still hold
words the owner deleted, so a speaker edit answers for it like a missing conversation. The one
exception is a capture still in progress: the phone's live transcript names speakers on that row
before any card exists. Such an edit never uses or returns a line inside a deleted part, and a
recording with a deleted part teaches no voice.
"""

from collections.abc import Mapping
from typing import Any

from database import conversation_disclosure, conversation_tombstones

# The capture's own clock and state. Notes, photos, claims and receipts stay behind.
_LIVE_FIELDS = (
    'id',
    'created_at',
    'started_at',
    'finished_at',
    'source',
    'language',
    'status',
    'recording',
    'transcript_segments',
)
_WITHHELD = 'speaker_edit_lines_withheld'


def require_assignable(
    transaction: Any, user_ref: Any, conversation_id: str, row: Mapping[str, Any], *, live_capture: bool
) -> None:
    """Raise ``LookupError`` unless the owner can see this row. Reads only, inside the assignment transaction."""
    from database.conversations import is_visible_conversation

    marker = user_ref.collection(conversation_tombstones.COLLECTION).document(conversation_id)
    if marker.get(transaction=transaction).exists:
        raise LookupError('Conversation not found')
    if not row.get('recording'):
        return
    # The same row the in-progress list hands the phone as its live conversation.
    if (
        not live_capture
        or row.get('status') != 'in_progress'
        or not is_visible_conversation(row, presentation=True, include_recordings=True, capture_only=True)
    ):
        raise LookupError('Conversation not found')


def readable_line_ids(uid: str, row: dict[str, Any]) -> set[str] | None:
    """Ids of a decoded live recording's lines outside every deleted part. None: nothing is withheld."""
    if not row.get('recording'):
        return None
    view = conversation_disclosure.disclose(uid, row, capture=True).row
    if view is row:
        return None
    if view is None:
        raise LookupError('Conversation not found')
    return {line['id'] for line in view['transcript_segments'] if line.get('id')}


def keep_readable(readable: set[str] | None, resolved: list[str]) -> list[str]:
    """The edited lines the owner can still see; an edit of deleted lines alone names nothing."""
    if readable is None:
        return resolved
    kept = [line_id for line_id in resolved if line_id in readable]
    if not kept:
        raise LookupError('Segment not found')
    return kept


def drop_unreadable(readable: set[str] | None, row: dict[str, Any]) -> dict[str, Any]:
    if readable is not None:
        row['transcript_segments'] = [line for line in row['transcript_segments'] if line.get('id') in readable]
        row[_WITHHELD] = True
    return row


def may_teach(row: Mapping[str, Any]) -> bool:
    """Whether the voice of a committed edit may be learned from this row."""
    return not row.get(_WITHHELD)


def response_row(row: dict[str, Any]) -> dict[str, Any]:
    """The assignment response: a card as stored, a live recording only as its lines and clock."""
    if not row.get('recording'):
        return row
    return {**{key: row[key] for key in _LIVE_FIELDS if key in row}, 'structured': {}}
