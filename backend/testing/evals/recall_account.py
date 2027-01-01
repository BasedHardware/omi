"""One invented account, asked for 150 things it saved: found, not found, or couldn't look.

Run by ``python -m testing.evals.mcp_chat_search_eval --account``. Offline and deterministic.
Only the Firestore client and the Typesense engine are replaced: the real writers fill the
index, the real tools answer, and an answer is scored from the text a model would read.

``not found`` is the bad outcome: the tool gave no hint that the saved fact might exist.
``couldn't look`` is an honest miss: the tool said that part of the account was not searched.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple
from unittest.mock import patch

from google.cloud.firestore_v1 import FieldFilter

from testing.evals import recall_account_corpus as corpus
from testing.evals.recall_account_corpus import Fact
from testing.evals.typesense_sim import SimulatedTypesense

UID = 'invented-owner'
FOUND, NOT_FOUND, COULD_NOT_LOOK = 'found', 'not found', "couldn't look"
_CONVERSATIONS, _MEMORIES = 'conversations', 'canonical_memory_atoms'
_SPOKEN_PAGES = 10
_ADMITS_A_GAP = (
    "couldn't look",
    'could not be retrieved',
    'could not be searched',
    'search incomplete',
    'transcript search unavailable',
)
# Said on every title search while the transcript index is off. It answers a question about
# speech honestly, and says nothing about whether titles were searched.
_SPEECH_NOT_SEARCHED = 'transcript text was not searched'


class _Refused(Exception):
    """The index refused a document that lacks a required field."""


class _IndexDown(Exception):
    def __init__(self) -> None:
        super().__init__('Service Unavailable')


class _Snapshot:
    exists = True
    create_time = update_time = None

    def __init__(self, path: str, row: Optional[Dict[str, Any]]):
        self.id = path.rsplit('/', 1)[-1]
        self.exists = row is not None
        self._row = row
        self.reference = SimpleNamespace(id=self.id, path=path)

    def to_dict(self) -> Optional[Dict[str, Any]]:
        return None if self._row is None else dict(self._row)


class _Query:
    def __init__(self, store: 'Store', path: str, filters: Tuple[Any, ...] = (), order: Tuple[Any, ...] = ()):
        self._store, self._path, self._filters, self._order = store, path, filters, order
        self._limit: Optional[int] = None
        self._after: Optional[Dict[str, Any]] = None

    def _copy(self, **changes: Any) -> '_Query':
        copied = _Query(self._store, self._path, self._filters, self._order)
        copied._limit, copied._after = self._limit, self._after
        for name, value in changes.items():
            setattr(copied, name, value)
        return copied

    def document(self, name: str) -> '_Document':
        return _Document(self._store, f'{self._path}/{name}')

    def where(self, *, filter: FieldFilter) -> '_Query':
        return self._copy(_filters=(*self._filters, filter))

    def order_by(self, field: str, direction: str = 'ASCENDING') -> '_Query':
        return self._copy(_order=(*self._order, (field, direction == 'DESCENDING')))

    def select(self, _fields: Iterable[str]) -> '_Query':
        return self

    def limit(self, size: int) -> '_Query':
        return self._copy(_limit=size)

    def start_after(self, cursor: Any) -> '_Query':
        return self._copy(
            _after=dict(cursor) if isinstance(cursor, dict) else {**cursor.to_dict(), '__name__': cursor.id}
        )

    def _rows(self) -> List[Tuple[str, Dict[str, Any]]]:
        rows = [(key, row) for key, row in self._store.rows(self._path).items() if self._matches(row)]
        for field, reverse in reversed(self._order):
            rows = [pair for pair in rows if field == '__name__' or field in pair[1]]
            rows.sort(key=lambda pair, f=field: pair[0] if f == '__name__' else pair[1][f], reverse=reverse)
        if self._after is not None:
            name = str(getattr(self._after['__name__'], 'id', self._after['__name__'])).rsplit('/', 1)[-1]
            keys = [key for key, _row in rows]
            rows = rows[keys.index(name) + 1 :]
        return rows[: self._limit]

    def _matches(self, row: Dict[str, Any]) -> bool:
        for clause in self._filters:
            if clause.field_path not in row:  # Firestore never matches an absent field.
                return False
            value, wanted = row[clause.field_path], clause.value
            compare: Dict[str, Callable[[], bool]] = {
                '==': lambda: value == wanted,
                'in': lambda: value in wanted,
                '>=': lambda: value is not None and value >= wanted,
                '<=': lambda: value is not None and value <= wanted,
            }
            if not compare[clause.op_string]():
                return False
        return True

    def stream(self, **_kwargs: Any) -> Iterator[_Snapshot]:
        for key, row in self._rows():
            self._store.reads += 1
            yield _Snapshot(f'{self._path}/{key}', row)

    def get(self, **_kwargs: Any) -> List[_Snapshot]:
        return list(self.stream())

    def count(self) -> Any:
        return SimpleNamespace(get=lambda **_kwargs: [[SimpleNamespace(value=len(self._rows()))]])


class _Document:
    def __init__(self, store: 'Store', path: str):
        self._store, self.path, self.id = store, path, path.rsplit('/', 1)[-1]

    def collection(self, name: str) -> _Query:
        return _Query(self._store, f'{self.path}/{name}')

    def get(self, *_args: Any, **_kwargs: Any) -> _Snapshot:
        self._store.reads += 1
        parent, _, key = self.path.rpartition('/')
        return _Snapshot(self.path, self._store.rows(parent).get(key))


class Store:
    """The Firestore reads these tools make, over plain dicts, with documents read counted."""

    def __init__(self) -> None:
        self._collections: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.reads = 0

    def rows(self, path: str) -> Dict[str, Dict[str, Any]]:
        return self._collections.setdefault(path, {})

    def collection(self, path: str) -> _Query:
        return _Query(self, path)

    def document(self, path: str) -> _Document:
        return _Document(self, path)

    def get_all(self, references: Iterable[Any], **_kwargs: Any) -> List[_Snapshot]:
        return [_Document(self, reference.path).get() for reference in references]


class _Index:
    """The simulator plus the writes that fill it. Refuses a document its schema would refuse."""

    def __init__(self) -> None:
        self.documents: Dict[str, List[Dict[str, Any]]] = {_CONVERSATIONS: [], _MEMORIES: []}
        self.refused = 0
        self._engine = SimulatedTypesense(self.documents)
        self.multi_search = self._engine
        self.collections = self

    def __getitem__(self, name: str) -> Any:
        def upsert(document: Dict[str, Any]) -> None:
            if name == _CONVERSATIONS and not (document.get('structured') or {}).get('category'):
                self.refused += 1
                raise _Refused('structured.category')
            self.documents[name].append(document)

        return SimpleNamespace(
            documents=SimpleNamespace(
                upsert=upsert, delete=lambda _params: {}, search=self._engine[name].documents.search
            )
        )


class _DownIndex:
    def __init__(self) -> None:
        self.collections = self.multi_search = self

    def __getitem__(self, _name: str) -> Any:
        return SimpleNamespace(documents=SimpleNamespace(search=self.perform))

    def perform(self, *_args: Any, **_kwargs: Any) -> Any:
        raise _IndexDown()


def _spread(planted: Sequence[Fact], filler: int, noun: str) -> List[Any]:
    """The facts at even distances among ``filler`` unremarkable rows, newest first."""
    rows: List[Any] = [f'{noun} {number:04d}: ordinary entry about laundry' for number in range(filler)]
    step = max(1, filler // (len(planted) or 1))
    for index, fact in reversed(list(enumerate(planted))):
        rows.insert(index * step, fact)
    return rows


def _text(row: Any) -> str:
    return row if isinstance(row, str) else row[1]


class Account:
    """The invented account in Firestore, and what the real index writers made of it."""

    def __init__(self) -> None:
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.store = Store()
        self.index = _Index()
        self._save_memories()
        self._save_tasks()
        self._save_conversations()

    def _save_memories(self) -> None:
        from utils.memory import atom_keyword_index

        newest_first = [
            *_spread(corpus.RECENT_MEMORIES, 75, 'Recent note'),
            *_spread(corpus.OLDER_MEMORIES, 865, 'Older note'),
            *_spread((*corpus.INDEXED_MEMORIES, *corpus.UNREACHABLE_MEMORIES), 60, 'Oldest note'),
        ]
        rows = self.store.rows(f'users/{UID}/memory_items')
        with (
            _index_access(self.index),
            patch.object(atom_keyword_index, 'ensure_canonical_apply_control_state', lambda *a, **k: None),
            patch.object(atom_keyword_index, 'external_write_fence', lambda *a, **k: contextlib.nullcontext()),
            patch.object(atom_keyword_index, 'ensure_memories_collection', lambda: None),
        ):
            for position, row in enumerate(newest_first):
                short_term = row in corpus.INDEXED_MEMORIES and corpus.INDEXED_MEMORIES.index(row) % 2 == 1
                item = _memory_item(
                    f'mem-{position:04d}', _text(row), self.now - timedelta(minutes=position), short_term
                )
                rows[item.memory_id] = item.model_dump(mode='python')
                if row in corpus.INDEXED_MEMORIES:
                    atom_keyword_index.upsert_atom_keyword_doc(item, db_client=self.store)

    def _save_tasks(self) -> None:
        opened = [
            *_spread(corpus.OPEN_TASKS[:5], 95, 'Recent chore'),
            *_spread(corpus.OPEN_TASKS[5:-3], 882, 'Older chore'),
            *_spread(corpus.OPEN_TASKS[-3:], 60, 'Oldest chore'),
        ]
        finished = [
            *_spread(corpus.FINISHED_TASKS[:2], 48, 'Recent errand'),
            *_spread(corpus.FINISHED_TASKS[2:], 40, 'Older errand'),
        ]
        rows = self.store.rows(f'users/{UID}/action_items')
        for completed, tasks in ((False, opened), (True, finished)):
            for position, row in enumerate(tasks):
                stamp = self.now - timedelta(hours=position + 1)
                rows[f'task-{int(completed)}-{position:04d}'] = {
                    'description': _text(row),
                    'completed': completed,
                    'created_at': stamp,
                    'updated_at': stamp,
                }

    def _save_conversations(self) -> None:
        from utils.conversations import typesense_index

        rows = self.store.rows(f'users/{UID}/conversations')
        with _index_access(self.index):
            for position, row in enumerate(_spread((*corpus.TITLED, *corpus.SPOKEN), 60, 'Chat')):
                stamp = self.now - timedelta(hours=position + 1)
                spoken = row in corpus.SPOKEN
                title, _, overview = ('Morning walk: small talk' if spoken else _text(row)).partition(': ')
                structured = {'title': title, 'overview': overview, 'category': 'other', 'emoji': '🧠'}
                if row in corpus.TITLED and corpus.TITLED.index(row) % 2 == 1:
                    del structured['category']
                key = f'conv-{position:04d}'
                rows[key] = {
                    'id': key,
                    'status': 'completed',
                    'discarded': False,
                    'created_at': stamp,
                    'started_at': stamp,
                    'finished_at': stamp + timedelta(minutes=10),
                    'structured': structured,
                    'transcript_segments': [
                        {
                            'id': f'{key}-0',
                            'text': _text(row) if spoken else 'Nice weather today.',
                            'speaker': 'SPEAKER_00',
                            'is_user': True,
                            'start': 0.0,
                            'end': 4.0,
                        }
                    ],
                }
                typesense_index.sync_conversation_index_after_write(
                    UID, key, firestore_client=self.store, db_client=self.store
                )


def _memory_item(memory_id: str, content: str, stamp: datetime, short_term: bool) -> Any:
    from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
    from models.product_memory import MemoryItem, MemoryItemStatus, MemoryLayer, ProcessingState

    evidence = MemoryEvidence(
        evidence_id=f'ev-{memory_id}',
        source_id=f'src-{memory_id}',
        source_type='conversation',
        source_version='v1',
        artifact_preservation=ArtifactPreservationState.preserved,
    )
    return MemoryItem(
        memory_id=memory_id,
        uid=UID,
        version=1,
        tier=MemoryLayer.short_term if short_term else MemoryLayer.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content=content,
        evidence=[evidence],
        source_state=SourceState.active,
        sensitivity_labels=[],
        visibility='private',
        user_asserted=True,
        captured_at=stamp,
        updated_at=stamp,
        expires_at=stamp + timedelta(days=90) if short_term else None,
        ledger_commit_id='commit-eval',
        ledger_sequence=1,
    )


@contextlib.contextmanager
def _index_access(client: Any) -> Iterator[None]:
    from utils.conversations import typesense_index
    from utils.memory import atom_keyword_index

    with (
        patch.dict(os.environ, {'TYPESENSE_HOST': 'offline.invalid', 'TYPESENSE_API_KEY': 'offline'}),
        patch.object(atom_keyword_index, '_typesense_client', lambda: client),
        patch.object(atom_keyword_index, 'user_allows_atom_keyword_index', lambda *a, **k: True),
        patch.object(atom_keyword_index, 'memories_collection_name', lambda: _MEMORIES),
        patch.object(typesense_index, '_typesense_client', lambda: client),
        patch.object(typesense_index, 'user_allows_conversation_index', lambda *a, **k: True),
    ):
        yield


@contextlib.contextmanager
def _tools(account: Account, index: Any) -> Iterator[Dict[str, Callable[[str], str]]]:
    """Every path a saved fact can be asked for through, as question in, model-facing text out."""
    import database.action_items as action_items_db
    import database.conversations as conversations_db
    from langchain_core.tools import BaseTool
    from utils.conversations import search as conversation_search
    from utils.mcp_server.handlers import action_items as task_handler
    from utils.mcp_server.handlers import memories as memory_handler
    from utils.memory import memory_service, read_resilience
    from utils.retrieval.tool_services import conversations as shared_conversations
    from utils.retrieval.tool_services import transcript_search
    from utils.retrieval.tools import conversation_tools, memory_tools

    store = account.store
    conversations = store.rows(f'users/{UID}/conversations')
    tasks = store.rows(f'users/{UID}/action_items')
    config = {'configurable': {'user_id': UID, 'user_timezone': 'UTC', 'conversations_collected': []}}

    def chat(tool: Any) -> Callable[[str], str]:
        function = getattr(tool, 'func') if isinstance(tool, BaseTool) else tool
        return lambda query: function(query=query, limit=5, config=config)

    def spoken(query: str) -> str:
        """Follow the continuation the tool hands out, as its text tells the model to."""
        text, cursor = '', None
        for _page in range(_SPOKEN_PAGES):
            text = shared_conversations.search_conversations_text(
                UID, 'Search saved transcript text', transcript_query=query, transcript_cursor=cursor
            )
            _, more, arguments = text.partition('Continue the same search with: ')
            if 'Source conversation:' in text or not more:
                break
            cursor = json.loads(arguments.split('\n', 1)[0]).get('transcript_cursor')
        return text

    def hydrate(_uid, ids, **_kwargs):
        return [dict(conversations[key]) for key in ids if key in conversations]

    def as_text(result: Any) -> str:
        return json.dumps(result, default=str, ensure_ascii=False)

    clock = shared_conversations.DisplayClock.utc()
    with (
        _index_access(index),
        patch.object(conversation_search, 'client', index),
        patch.object(conversation_search, '_get_typesense_search_client', lambda _budget: index),
        patch.object(memory_handler, 'db', store),
        patch.object(memory_tools, 'firestore_db', store),
        patch.object(memory_service.memories_db, 'recent_search_memories', lambda *a, **k: []),
        patch.object(memory_service, 'visible_records', lambda _uid, records, **_k: records),
        patch.object(getattr(read_resilience, '_retry_allowance'), 'take', lambda: True),
        patch.object(action_items_db, 'db', store),
        patch.object(
            action_items_db,
            'get_action_items_by_ids',
            lambda _uid, ids: [{**tasks[key], 'id': key} for key in ids if key in tasks],
        ),
        patch.object(task_handler, 'visible_action_items', lambda _uid, rows, **_k: rows),
        patch.object(conversations_db, 'get_conversations_by_id', hydrate),
        patch.object(conversations_db, 'get_conversations_by_id_without_photos', hydrate),
        patch.object(conversation_tools.users_db, 'get_people_by_ids', lambda *a, **k: []),
        patch.object(conversation_tools, 'get_user_name', lambda *a, **k: 'User'),
        patch.object(shared_conversations, 'get_user_name', lambda *a, **k: 'User'),
        patch.object(shared_conversations, 'clock_for_uid', lambda _uid: clock),
        patch.object(transcript_search, 'read_transcript_search_page', _transcript_page(account)),
    ):
        yield {
            'memories, assistant': lambda q: as_text(memory_handler.search_memories_core(UID, q, limit=5)),
            'memories, chat': chat(memory_tools.search_memories_tool),
            'tasks': lambda q: as_text(task_handler.search_action_items(UID, {'query': q, 'limit': 5})),
            'conversations, chat': chat(conversation_tools.search_conversations_tool),
            'conversations, desktop': lambda q: shared_conversations.search_conversations_text(UID, q),
            'spoken words': spoken,
        }


def _transcript_page(account: Account) -> Callable[..., Any]:
    """Newest-first pages of the stored conversations. The cursor here is only an offset."""
    from database.transcript_search import TRANSCRIPT_PAGE_SIZE, TranscriptScanPage, TranscriptScanRow

    rows = list(account.store.rows(f'users/{UID}/conversations').values())

    def page(_uid: str, _query: str, *, cursor: Optional[str] = None, **_kwargs: Any) -> TranscriptScanPage:
        start = int(cursor or 0)
        window = rows[start : start + TRANSCRIPT_PAGE_SIZE]
        scanned = [TranscriptScanRow(dict(row), str(start + at)) for at, row in enumerate(window, start=1)]
        return TranscriptScanPage(scanned, exhausted=len(window) < TRANSCRIPT_PAGE_SIZE)

    return page


# What is asked, through which path, and under which name it is scored.
_GROUPS: Tuple[Tuple[str, str, Tuple[Fact, ...]], ...] = (
    ('memories: in the newest 100', 'memories, assistant', corpus.RECENT_MEMORIES),
    ('memories: older', 'memories, assistant', corpus.OLDER_MEMORIES),
    ('memories: older, through chat', 'memories, chat', corpus.OLDER_MEMORIES),
    ('memories: only the index reaches them', 'memories, assistant', corpus.INDEXED_MEMORIES),
    ('memories: nothing reaches them', 'memories, assistant', corpus.UNREACHABLE_MEMORIES),
    ('tasks: open, in the newest 100', 'tasks', corpus.OPEN_TASKS[:5]),
    ('tasks: open, older', 'tasks', corpus.OPEN_TASKS[5:-3]),
    ('tasks: open, past the newest 1,000', 'tasks', corpus.OPEN_TASKS[-3:]),
    ('tasks: finished', 'tasks', corpus.FINISHED_TASKS),
    ('conversations: title or summary, chat', 'conversations, chat', corpus.TITLED),
    ('conversations: title or summary, desktop', 'conversations, desktop', corpus.TITLED),
    ('spoken only: transcript search', 'spoken words', corpus.SPOKEN),
    ('spoken only: ordinary search, chat', 'conversations, chat', corpus.SPOKEN),
)


@dataclass(frozen=True)
class Answer:
    group: str
    index_up: bool
    fact: Fact
    outcome: str
    reads: int


def outcome_of(text: str, answer: str, *, about_speech: bool) -> str:
    if answer in text:
        return FOUND
    lowered = text.casefold()
    if any(marker in lowered for marker in _ADMITS_A_GAP) or (about_speech and _SPEECH_NOT_SEARCHED in lowered):
        return COULD_NOT_LOOK
    return NOT_FOUND


def run() -> List[Answer]:
    """Every fact through every path that should reach it, with the keyword index up and then down."""
    answers: List[Answer] = []
    with patch.dict(os.environ, {'OMI_PINECONE_ENABLED': 'false', 'OMI_LEXICAL_RECALL_ENABLED': 'true'}):
        account = Account()
        for index_up in (True, False):
            with _tools(account, account.index if index_up else _DownIndex()) as tools:
                for group, path, facts in _GROUPS:
                    for fact in facts:
                        before = account.store.reads
                        text = tools[path](fact[2])
                        outcome = outcome_of(text, fact[3], about_speech=group.startswith('spoken'))
                        answers.append(Answer(group, index_up, fact, outcome, account.store.reads - before))
    return answers


def tally(answers: Iterable[Answer]) -> Counter[str]:
    return Counter(answer.outcome for answer in answers)


def render(answers: Sequence[Answer]) -> str:
    def cells(rows: Sequence[Answer]) -> str:
        counts = tally(rows)
        return ' | '.join(str(counts[outcome]) for outcome in (FOUND, NOT_FOUND, COULD_NOT_LOOK))

    lines = [
        f'| Asked for | Index up: {FOUND} | {NOT_FOUND} | {COULD_NOT_LOOK} | Index down: {FOUND} | {NOT_FOUND} | '
        f'{COULD_NOT_LOOK} |',
        '|---|---|---|---|---|---|---|',
    ]
    slices: List[Tuple[str, Callable[[Answer], bool]]] = [('**all**', lambda answer: True)]
    slices += [(name, lambda answer, n=name: answer.group == n) for name, _path, _facts in _GROUPS]
    slices += [(name, lambda answer, c=code: answer.fact[0] == c) for code, name in _LANGUAGES]
    for name, selects in slices:
        rows = [answer for answer in answers if selects(answer)]
        up, down = [a for a in rows if a.index_up], [a for a in rows if not a.index_up]
        lines.append(f'| {name} | {cells(up)} | {cells(down)} |')
    return '\n'.join(lines)


_LANGUAGES = (('en', 'English'), ('es', 'Spanish'), ('ja', 'Japanese'))
