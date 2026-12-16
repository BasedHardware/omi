"""Live action items: the production notes agent on one labeled conversation.

Runs `conversation_processing.get_conversation_notes`, the one-shot serving path, with three seams held fixed the
way Omi's own one-shot notes tests hold them:

1. the model is injected (`get_llm`), and the per-request isolation wrapper passes it through;
2. the profile-name lookup returns the day's owner instead of reading Firestore;
3. the clock reads the conversation's start time, so "by Friday" resolves against the day it was said and past-due
   clearing does not erase every due date in a November dataset.

The agentic notes writer is turned off for the run (`CONVERSATION_NOTES_AGENT_ENABLED=false`), so the eval scores the
one-shot path. Action items are the owner's task list. Open loops (on by default in production) carry what the owner
delegated and what others committed to; both come back, tagged with the list they came from.
"""

from __future__ import annotations

import asyncio
import os
import threading
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, AsyncIterator, Iterator, Sequence

from evals.memory_accuracy.adapter import Invoker, production_people, transcript_segments
from evals.memory_accuracy.contracts import Conversation, Day
from utils.conversations import transcript_for_llm
from utils.llm import conversation_processing, notes_packet
from utils.llm.conversation_prompt_context import build_conversation_prompt_prefix

UID = 'memory-accuracy-eval'
TIMEZONE = 'UTC'
ENV = {'OMI_SHAPED_AGENT_MODE': 'on', 'CONVERSATION_NOTES_AGENT_ENABLED': 'false'}

_local = threading.local()
_install_lock = threading.Lock()
_installed = False


class _ConversationClock(datetime):
    """`datetime` whose now() is the start of the conversation being processed on this thread."""

    @classmethod
    def now(cls, tz: Any = None) -> '_ConversationClock':
        fixed: datetime | None = getattr(_local, 'now', None)
        current = fixed if fixed is not None else datetime.now(timezone.utc)
        current = current.astimezone(tz) if tz is not None else current
        return cls.fromtimestamp(current.timestamp(), current.tzinfo)


def _owner_name(*_args: Any, **_kwargs: Any) -> str:
    return str(getattr(_local, 'owner_name', '') or '')


@asynccontextmanager
async def _passthrough(model: Any) -> AsyncIterator[Any]:
    yield model


def _thread_model(*_args: Any, **_kwargs: Any) -> Any:
    model = getattr(_local, 'model', None)
    if model is None:
        raise RuntimeError('notes model requested outside an eval conversation')
    return model


_SEAMS: tuple[tuple[Any, str, Any], ...] = (
    (transcript_for_llm, 'get_user_name', _owner_name),
    (conversation_processing, 'isolated_notes_model', _passthrough),
    (conversation_processing, 'datetime', _ConversationClock),
    (notes_packet, 'datetime', _ConversationClock),  # the v2 notes packet's current_local_iso
    (conversation_processing, 'get_llm', None),
)
_saved: list[tuple[Any, str, Any]] = []
_saved_env: dict[str, str | None] = {}


def install() -> None:
    """Hold the seams fixed for the run. Values are per thread, so workers can run in parallel."""
    global _installed
    with _install_lock:
        if _installed:
            return
        for key, value in ENV.items():
            _saved_env[key] = os.environ.get(key)
            os.environ[key] = value
        for module, name, replacement in _SEAMS:
            _saved.append((module, name, getattr(module, name)))
            setattr(module, name, replacement or _thread_model)
        _installed = True


def restore() -> None:
    """Undo install(): the production modules and environment go back to what they were."""
    global _installed
    with _install_lock:
        for module, name, original in reversed(_saved):
            setattr(module, name, original)
        _saved.clear()
        for key, value in _saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        _saved_env.clear()
        _installed = False


class _AsyncModel:
    """Adapts a sync `.invoke(messages)` client to the `ainvoke` the notes path awaits."""

    model_name = 'memory-accuracy-eval'

    def __init__(self, llm: Invoker):
        self.llm = llm

    async def ainvoke(self, messages: Sequence[Any]) -> SimpleNamespace:
        response = await asyncio.to_thread(self.llm.invoke, messages)
        return SimpleNamespace(content=str(getattr(response, 'content', response)))


@contextmanager
def _conversation_scope(day: Day, conversation: Conversation, llm: Invoker) -> Iterator[None]:
    _local.now = started_at(conversation)
    _local.owner_name = day.owner_name
    # get_llm is called inside the notes path on this thread; route it to this conversation's model.
    _local.model = _AsyncModel(llm)
    try:
        yield
    finally:
        _local.now = None
        _local.owner_name = None
        _local.model = None


def started_at(conversation: Conversation) -> datetime:
    value = conversation.started_at
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def extract_action_items(day: Day, conversation: Conversation, llm: Invoker) -> list[dict[str, Any]]:
    """One production notes run. Raises on model or parse failure so a broken run is never scored as empty."""
    install()
    with _conversation_scope(day, conversation, llm):
        segments = transcript_segments(day, conversation)
        record = SimpleNamespace(id=conversation.id, transcript_segments=segments, speaker_resolution=None)
        transcript, speaker_map = transcript_for_llm.conversation_transcript_and_speaker_map(
            UID, record, production_people(day)
        )
        prefix = build_conversation_prompt_prefix(
            conversation_id=conversation.id,
            transcript=transcript,
            started_at=started_at(conversation),
            timezone_name=TIMEZONE,
            language_code='en',
            speaker_map=speaker_map,
            uid=UID,
        )
        open_loops: dict[str, Any] = {}
        notes = conversation_processing.get_conversation_notes(
            prefix,
            uid=UID,
            open_loop_out=open_loops,
            started_at=started_at(conversation),
            language_code='en',
            output_language_code='en',
            tz=TIMEZONE,
            task_intelligence_capture=False,
        )
    extractions = open_loops.get('extractions') or {}
    loops = [
        {'description': entry['what'], 'owner': entry.get('who') or 'unknown', 'list': field}
        for field in ('delegated_by_user', 'commitments_by_others')
        for entry in extractions.get(field) or []
    ]
    return [
        {
            'list': 'action_items',
            'description': item.description,
            # Every returned item lands on the owner's task list; owner_name says whose task the model thinks it is.
            'owner': item.owner_name or day.owner_name,
            'due': due_date(item),
            'due_kind': due_kind(item),
        }
        for item in notes.action_items
    ] + loops


def due_kind(item: Any) -> str:
    due = getattr(item, 'due', None)
    return due.kind if due is not None else ('instant' if item.due_at else 'none')


def due_date(item: Any) -> str | None:
    """The day the task is due as production stores it: a local date, or the date of an instant."""
    due = getattr(item, 'due', None)
    if due is not None and due.kind == 'date':
        return due.date
    if due is not None and due.kind == 'instant' and due.instant is not None:
        return due.instant.date().isoformat()
    return item.due_at.date().isoformat() if item.due_at else None
