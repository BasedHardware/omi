"""What of a conversation is sent to an app or a webhook: no more than an app can read of it."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
import logging
import time
from typing import Any
import zlib

from pydantic import BaseModel, ValidationError

from database import conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from models.conversation import Conversation
from models.conversation_photo import ConversationPhoto
from models.structured import ActionItem
from utils.conversations.action_item_extraction import tasks_left_out
from utils.conversations.factory import deserialize_conversation
from utils.conversations.media_disclosure import READ_ERRORS, visible_cards
from utils.conversations.pre_pairing_quarantine import utc_datetime
from utils.other.list_budget import LIST_READ_DEFAULT_BUDGET_SECONDS, ListReadBudget, ListReadBudgetExhausted

logger = logging.getLogger(__name__)

# A day of a thousand conversations takes about three small documents each.
MAX_DOCUMENTS = 10_000

# A conversation that became one of these while its send waited is announced to nobody.
_TAKEN_BACK = (
    ('discarded', True),
    ('deleted', True),
    ('recording', True),
    ('home_hidden', True),
    ('v3_quiet_repair', True),
    ('status', 'failed'),
    ('data_protection_level', 'private'),
    ('processing_tier', 'historical'),
)

# How a conversation is stored, not what was said in it. One that nothing was taken from keeps its sender's form.
_FORM = (
    'recorded_start',
    'recorded_end',
    'arrival_at',
    'clock',
    'transcript_segments_compressed',
    'updated_at',
    'data_protection_level',
)


def _as_held(stored: Any, held: Any) -> Any:
    """What is stored, written as its sender holds it where both say the same. The database turns times into UTC."""
    if stored == held:
        return held
    if isinstance(stored, datetime) and isinstance(held, datetime):
        return held if utc_datetime(stored) == utc_datetime(held) else stored
    if isinstance(stored, BaseModel) and type(stored) is type(held):
        now = {name: _as_held(getattr(stored, name), getattr(held, name)) for name in type(stored).model_fields}
        return held.model_copy(update={name: new for name, new in now.items() if new is not getattr(held, name)})
    if isinstance(stored, dict) and isinstance(held, dict):
        return {key: _as_held(value, held.get(key)) for key, value in stored.items()}
    if isinstance(stored, list) and isinstance(held, list) and len(stored) == len(held):
        return [_as_held(one, other) for one, other in zip(stored, held)]
    return stored


def _whose(task: ActionItem) -> tuple[Any, ...]:
    """What says which task it is, and whose."""
    return task.description, task.owner_name, task.capture_owner, task.reminder_intent is not None


def _whose_and_where(task: ActionItem) -> tuple[Any, ...]:
    """What else tells two such tasks apart, until the owner corrects the line that one of them comes from."""
    return *_whose(task), task.context, tuple(task.source_segment_ids)


def _tasks_of_sender(stored: list[ActionItem], conversation: Conversation) -> list[ActionItem]:
    """The stored tasks in the order of the sender, without those that it left out. Later ones come last."""
    held, left_out = conversation.structured.action_items, tasks_left_out(conversation)
    kept = stored
    for same in (_whose_and_where, _whose) if left_out else ():
        theirs = set(map(same, left_out)) - set(map(same, held))
        kept = [task for task in kept if same(task) not in theirs]
    places: dict[tuple[Any, ...], list[int]] = {}
    for place in reversed(range(len(held))):
        places.setdefault(_whose(held[place]), []).append(place)
    placed = [(places[_whose(task)].pop() if places.get(_whose(task)) else len(held), task) for task in kept]
    return [task for _, task in sorted(placed, key=lambda pair: pair[0])]


def _photos_of_sender(stored: list[ConversationPhoto], held: list[ConversationPhoto]) -> list[ConversationPhoto]:
    """The stored photos in the order of the sender. The database gives them by id, with how each is stored."""
    place = {photo.id: number for number, photo in enumerate(held)}
    form = {photo.id: {'data_protection_level': photo.data_protection_level} for photo in held}
    photos = sorted(stored, key=lambda photo: place.get(photo.id, len(place)))
    return [photo.model_copy(update=form.get(photo.id)) for photo in photos]


def read_budget() -> ListReadBudget:
    """What one question about an account's conversations may read."""
    deadline = time.monotonic() + LIST_READ_DEFAULT_BUDGET_SECONDS
    return ListReadBudget(deadline_monotonic=deadline, max_documents=MAX_DOCUMENTS)


@contextmanager
def ask_again_if_unread() -> Iterator[None]:
    """A read that failed says nothing about the conversation. It raises ConversationMarkersUnavailable.

    So does a stored field that cannot be decoded: whoever would receive the conversation has no part in it.
    """
    try:
        yield
    except (*READ_ERRORS, conversations_db.transcript_pointer.TranscriptPointerError, ListReadBudgetExhausted) as error:
        raise ConversationMarkersUnavailable('Conversation unavailable') from error
    except (AttributeError, LookupError, TypeError, ValueError, zlib.error) as error:
        logger.warning('event=conversation_read outcome=undecodable exception_type=%s', type(error).__name__)
        raise ConversationMarkersUnavailable('Conversation undecodable') from error


def stored_row(uid: str, conversation_id: str) -> dict[str, Any] | None:
    """The stored conversation with all of its words, or ConversationMarkersUnavailable. None: there is none."""
    with ask_again_if_unread():
        row = conversations_db.get_conversation(uid, conversation_id, include_transcript_decode_status=True)
    if row is None:
        return None
    if row.pop('_recovery_transcript_decoded', None) is False:
        # The reader gives such a row without its lines, as if nothing had been said.
        raise ConversationMarkersUnavailable('Conversation undecodable')
    if row.get('has_transcript_corrections') and any(
        'original_text' not in line for line in row.get('transcript_segments') or []
    ):
        # The reader could not apply them, and shows the words its owner has corrected.
        raise ConversationMarkersUnavailable('Corrections unreadable')
    return row


def live_transcript_allowed(uid: str, conversation_id: str, segments: list[dict]) -> bool:
    """Listen can publish before the first write and merges adjacent utterances in storage."""
    from utils.conversations import media_disclosure, recording_intervals

    if not conversation_id or '/' in conversation_id:
        return False
    with ask_again_if_unread():
        fields = [
            *media_disclosure.LIVE_SOURCE_FIELDS,
            '_v3_unreadable',
            '_recovery_transcript_decoded',
            'has_sync_speech_revision',
            'external_data.merge_metadata',
            'merge_target_job_id',
        ]
        row = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=fields, timeout=2.0)
        claims = (row or {}).get('claims') or []
        if not isinstance(claims, list):
            return False
        keys = {conversation_id}
        for claim in claims:
            key = claim.get('conversation_id') if isinstance(claim, dict) else None
            if not isinstance(key, str) or not key or '/' in key:
                return False
            keys.add(key)
        if deleted_ids(uid, keys, compact=True):
            return False
        if row is None:
            return True
        if (
            not row
            or row.get('is_locked')
            or row.get('_v3_unreadable')
            or row.get('_recovery_transcript_decoded') is False
            or row.get('sync_merged_into')
            or row.get('v3_claims_transferred_to')
            or row.get('owner_uid', uid) != uid
            or row.get('id', conversation_id) != conversation_id
            or row.get('deleted_spans')
            or row.get('send_blocked_spans')
            or not media_disclosure.is_visible(uid, conversation_id, row, marked=False, strict=True)
        ):
            return False
        # The fragment is the outgoing content. Persisted line boundaries can
        # differ after continuation, and a new utterance may not be stored yet.
        row.update(id=conversation_id, transcript_segments=segments)
        if not (row.get('v3_recording_ids') or row.get('sync_merged_from') or recording_intervals.needs_evidence(row)):
            return True
        views = media_disclosure.visible_cards(uid, [row], for_search=True, require_sources=True)
        return bool(views) and views[0] is row


def live_batch_check(uid, conversation_id, segments):
    """Share one in-flight check, including its failure, only among active sinks of this batch."""
    import asyncio
    from utils.executors import db_executor, run_blocking

    pending = None

    async def allowed():
        nonlocal pending
        if conversation_id is None:
            return True
        if pending is None:
            pending = asyncio.create_task(
                run_blocking(db_executor, live_transcript_allowed, uid, conversation_id, segments)
            )
        return await asyncio.shield(pending)

    return allowed


def transcript_current(uid: str, conversation_id: str, segments: list[dict]) -> bool:
    """A queued transcript can outlive its source or a particular version of a line."""
    if not conversation_id or '/' in conversation_id:
        return False
    with ask_again_if_unread():
        row = stored_row(uid, conversation_id)
        if (
            not row
            or row.get('is_locked')
            or row.get('id', conversation_id) != conversation_id
            or row.get('owner_uid', uid) != uid
            or row.get('sync_merged_into')
            or row.get('v3_claims_transferred_to')
        ):
            return False
        row.setdefault('id', conversation_id)
        cards = visible_cards(uid, [row], for_search=True, require_sources=True, budget=read_budget())
        if not cards or cards[0] is not row:
            return False

        def signature(line):
            location = line.get('id') or (line.get('start'), line.get('end'))
            return location, line.get('text'), line.get('original_text')

        current = {signature(line) for line in row.get('transcript_segments') or []}
        return all(signature(line) in current for line in segments)


def as_sent(
    uid: str, conversation: Conversation, *, still_owed: Callable[[dict[str, Any]], bool] | None = None
) -> Conversation | None:
    """The stored conversation as an app could read it now. None: nothing of it may be sent, and that does not change.

    The one the caller holds only names it: it may be older. Ask right before each send, because a send can wait.
    ``still_owed`` is the caller's own rule for the stored row. Raises ConversationMarkersUnavailable when the
    conversation cannot be read.
    """
    row = stored_row(uid, conversation.id)
    if row is None:
        with ask_again_if_unread():
            if deleted_ids(uid, [conversation.id]):
                return None
        # The caller has seen it, so this is a failed read.
        raise ConversationMarkersUnavailable('Conversation unreadable')
    if still_owed is not None and not still_owed(row):
        return None
    if row.get('is_locked') or any(
        row.get(field) == value and getattr(conversation, field, None) != value for field, value in _TAKEN_BACK
    ):
        return None
    row.setdefault('id', conversation.id)
    with ask_again_if_unread():
        cards = visible_cards(uid, [row], budget=read_budget())
    if not cards:
        return None
    try:
        sent = deserialize_conversation(cards[0])
    except ValidationError as error:
        # The caller had it in one piece, so this row says nothing about whoever would receive it.
        raise ConversationMarkersUnavailable('Conversation unreadable') from error
    if cards[0] is not row:
        return sent
    form = {field: getattr(conversation, field) for field in _FORM}
    # The old copy of the app results is made with the object, so its sender may hold it without the later ones.
    form['plugins_results'] = [result for result in sent.plugins_results if result in conversation.plugins_results]
    form['photos'] = _photos_of_sender(sent.photos, conversation.photos)
    tasks = _tasks_of_sender(sent.structured.action_items, conversation)
    form['structured'] = sent.structured.model_copy(update={'action_items': tasks})
    return _as_held(sent.model_copy(update=form), conversation)
