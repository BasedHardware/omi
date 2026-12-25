"""Save one model's output with the production code, then read back what a person would find.

``process_conversation`` runs whole: the relevance decision, notes parsing and repair, the persist, the memory
extractor with its quote grounding and gate, and the task filter and due-date rules. Only its edges are replaced:
Firestore and Redis by the in-memory fakes of the end-to-end tests, the wall clock by the conversation's own time, and
each model by ``model(feature, messages) -> text``. Work that writes no note, task or memory (webhooks, vectors, goals,
apps, the profile refresh) is not run.

Import nothing from ``utils`` or ``database`` before calling :func:`boot`: both build their clients on import.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any, Callable, Sequence

from evals.notes_quality.dataset import Conversation

FEATURES = ('conv_discard', 'conv_structure', 'memory_l1')
Model = Callable[[str, Sequence[Any]], str]

ENV = {
    'OMI_ENV_STAGE': 'offline',
    'LOCAL_DEVELOPMENT': 'true',
    'ENCRYPTION_SECRET': 'notes-quality-invented-data-only-32chars',
    'FIREBASE_PROJECT_ID': 'notes-quality',
    'GOOGLE_CLOUD_PROJECT': 'notes-quality',
    'OPENAI_API_KEY': 'unused',
    'ANTHROPIC_API_KEY': 'unused',
    'OPENROUTER_API_KEY': 'unused',
    'GOOGLE_API_KEY': 'unused',
    'MEMORY_ENABLED': 'on',
    'OMI_SHAPED_AGENT_MODE': 'on',
    'CONVERSATION_NOTES_SCALED_DETAIL_ENABLED': 'true',
    # The multi-turn writer for long recordings needs live tools; every recording uses the one-shot writer here.
    'CONVERSATION_NOTES_AGENT_ENABLED': 'false',
    # A second model later sorts saved memories into keep, review and archive. This measures what capture saved.
    'MEMORY_OBSERVATION_INTAKE_ENABLED': 'false',
    'TYPESENSE_CONVERSATION_INDEX_WRITES': '0',
}


@dataclass(frozen=True)
class SavedTask:
    text: str
    due: datetime | None


@dataclass(frozen=True)
class SavedMemory:
    id: str
    text: str
    about_owner: bool  # stored with the owner as its subject


@dataclass(frozen=True)
class Saved:
    """What is in the account after one conversation."""

    discarded: bool
    title: str = ''
    note: str = ''
    tasks: tuple[SavedTask, ...] = ()
    memories: tuple[SavedMemory, ...] = ()
    error: str = ''
    features: tuple[str, ...] = field(default=())  # the models that were asked


class _Recorded:
    """The one-shot chat model the notes and memory code call."""

    model_name = 'notes-quality'

    def __init__(self, feature: str):
        self.feature = feature

    def bind(self, **_kwargs: Any) -> '_Recorded':
        return self

    def invoke(self, messages: Any, **_kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(content=_ask(self.feature, messages), usage_metadata=None)

    async def ainvoke(self, messages: Any, **_kwargs: Any) -> SimpleNamespace:
        return self.invoke(messages)


_current: dict[str, Any] = {'model': None, 'asked': [], 'name': '', 'errors': []}
_booted: SimpleNamespace | None = None


def _ask(feature: str, messages: Any) -> str:
    _current['asked'].append(feature)
    if hasattr(messages, 'to_messages'):
        messages = messages.to_messages()
    try:
        return _current['model'](feature, messages)
    except Exception as exc:
        _current['errors'].append(exc)
        raise


def boot() -> SimpleNamespace:
    """Import the product on the fakes, once per process."""
    global _booted
    if _booted is not None:
        return _booted
    if 'utils.conversations.process_conversation' in sys.modules:
        raise RuntimeError('boot() must run before the product is imported: use a fresh process')
    os.environ.update(ENV)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'testing' / 'e2e'))
    logging.disable(logging.ERROR)

    import dotenv
    import google.auth
    from google.auth.credentials import AnonymousCredentials

    dotenv.load_dotenv = lambda *_a, **_k: False
    google.auth.default = lambda *_a, **_k: (AnonymousCredentials(), ENV['GOOGLE_CLOUD_PROJECT'])
    from fakes.firestore import patch_google_firestore, setup_fake_firestore
    from fakes.redis import patch_redis_client, setup_fake_redis

    store, redis = setup_fake_firestore(), setup_fake_redis()
    patch_google_firestore()
    patch_redis_client()

    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    import database.action_items as action_items_db
    import database.auth as auth_db
    import database.conversations as conversations_db
    from database._client import db as db_client
    from models.conversation import CreateConversation
    from models.transcript_segment import TranscriptSegment
    from testing.pipeline_lab.stack.clock import LabClock, installed_clock
    from utils.conversations import process_conversation as pc
    from utils.llm import conversation_processing as notes, working_observations as memory
    from utils.memory import read_resilience
    from utils.memory.memory_service import MemoryService

    def get_llm(feature: str, *_args: Any, **_kwargs: Any) -> Any:
        if feature not in FEATURES:
            raise RuntimeError(f'unexpected model {feature!r}: add it to FEATURES')
        if feature == 'conv_discard':  # this one is composed into a LangChain pipe
            return RunnableLambda(lambda messages: AIMessage(content=_ask(feature, messages)))
        return _Recorded(feature)

    @asynccontextmanager
    async def isolated(model: Any, **_kwargs: Any) -> Any:
        yield model

    def account(uid: str, **_kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(
            uid=uid,
            email='owner@example.com',
            email_verified=True,
            phone_number=None,
            display_name=_current['name'],
            photo_url=None,
            disabled=False,
            user_metadata=SimpleNamespace(creation_timestamp=1_700_000_000_000),
        )

    def run_now(_executor: Any, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        if function is pc._save_action_items:
            function(*args, **kwargs)

    notes.get_llm = memory.get_llm = get_llm
    notes.isolated_notes_model = isolated
    auth_db.auth = SimpleNamespace(get_user=account)
    pc.get_available_apps = lambda _uid: []
    pc.submit_with_context = run_now
    pc.ai_profile_refresh = SimpleNamespace(schedule_refresh=lambda *_a, **_k: None)

    clock = LabClock(datetime(2026, 10, 1, tzinfo=timezone.utc), tick=False)
    installed = installed_clock(clock)
    installed.__enter__()  # for the life of the process, so it is kept in the namespace below
    _booted = SimpleNamespace(
        store=store,
        redis=redis,
        clock=clock,
        installed_clock=installed,
        process=pc.process_conversation,
        create=CreateConversation,
        segment=TranscriptSegment,
        conversations=conversations_db,
        action_items=action_items_db,
        memories=MemoryService(db_client=db_client),
        read_resilience=read_resilience,
    )
    return _booted


def _segments(product: SimpleNamespace, conversation: Conversation) -> list[Any]:
    """The transcript as Omi would hold it, with the speaker labels this recording is meant to have."""
    order: dict[str, int] = {}
    segments = []
    for line in conversation.lines:
        voice = 'all' if conversation.heard == 'one-voice' else line.label
        known = conversation.heard == 'labelled' and voice == conversation.owner
        identity = {'speaker_identity_status': 'user', 'speaker_match_source': 'conversation_voice'} if known else {}
        segment = product.segment(id=line.id, text=line.text, is_user=known, start=line.start, end=line.end, **identity)
        segment.assign_resolved_speaker(order.setdefault(voice, len(order)), f'conversation:{conversation.id}')
        segments.append(segment)
    return segments


def new_account(uid: str, conversation: Conversation) -> None:
    """Open ``uid`` for the owner of ``conversation``. Use each uid once per process: the product caches by uid."""
    product = boot()
    product.redis.flushall()
    product.store.collection('users').document(uid).set(
        {'name': conversation.owner_name, 'language': conversation.language, 'time_zone': conversation.timezone}
    )


def save(uid: str, conversation: Conversation, model: Model) -> Saved:
    """Process one conversation in ``uid``'s account and read the result back from the store."""
    product = boot()
    _current.update(model=model, asked=[], errors=[], name=conversation.owner_name)
    finished = conversation.finished_at.astimezone(timezone.utc)
    before = {m.id for m in memories_of(uid)}
    product.clock.set(finished + timedelta(minutes=2))
    try:
        result = product.process(
            uid,
            conversation.language,
            product.create(
                started_at=conversation.started_at.astimezone(timezone.utc),
                finished_at=finished,
                source='omi',
                language=conversation.language,
                transcript_segments=_segments(product, conversation),
            ),
        )
    except Exception as exc:
        # The person has no note. A model failure is reported as itself, so a live run can stop on its budget.
        if _current['errors']:
            raise _current['errors'][0] from exc
        return Saved(discarded=True, error=f'{type(exc).__name__}: {exc}', features=tuple(_current['asked']))
    row = product.conversations.get_conversation(uid, result.id) or {}
    if not row:
        return Saved(discarded=True, error='not stored', features=tuple(_current['asked']))
    structured = row.get('structured') or {}
    sections = [
        f"{section.get('heading') or ''}\n{section.get('body_markdown') or ''}"
        for section in structured.get('sections') or ()
    ]
    discarded = bool(row.get('discarded'))
    return Saved(
        discarded=discarded,
        title='' if discarded else str(structured.get('title') or ''),
        note='' if discarded else '\n'.join([str(structured.get('overview') or ''), *sections]),
        tasks=tuple(
            SavedTask(str(item.get('description') or ''), item.get('due_at'))
            for item in product.action_items.get_action_items(uid, conversation_id=result.id)
        ),
        memories=tuple(m for m in memories_of(uid) if m.id not in before),
        features=tuple(_current['asked']),
    )


def memories_of(uid: str) -> tuple[SavedMemory, ...]:
    """Every memory that stands in the account, as the product lists them."""
    product = boot()
    # Reads share one process-wide allowance of a token a second, which protects a server, not this loop.
    product.read_resilience._retry_allowance = product.read_resilience.RetryAllowance()
    return tuple(
        SavedMemory(m.id, m.content, str(getattr(m.subject_attribution, 'value', m.subject_attribution)) == 'user')
        for m in product.memories.read(uid, limit=500)
    )
