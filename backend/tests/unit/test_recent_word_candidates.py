"""Search finds a saved memory by its words when no index has it, and says when it could not look.

Everything below the Firestore client and the keyword index is the real code.
"""

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import DeadlineExceeded
from prometheus_client import REGISTRY

from tests.unit.test_indexed_list_read_path import NOW, Db, _row
from utils import memory_search_coverage as coverage_mod
from utils.memory import atom_keyword_index, canonical_memory_adapter, memory_service, recent_word_candidates
from utils.memory import read_resilience
from utils.memory_search_coverage import track_search_coverage
from utils.other.list_budget import ListReadBudget
from utils.retrieval.tool_services import memories as memory_text

UID = 'list-user'


class _Store(Db):
    """The scan fake plus point reads, so the caller's hydration runs too."""

    def __init__(self, contents, **overrides):
        # Oldest first in `contents`; the last one is the newest.
        rows = [
            {**_row(f'm{at:04d}'), 'content': text, 'updated_at': NOW - timedelta(minutes=len(contents) - at)}
            for at, text in enumerate(contents)
        ]
        super().__init__([{**row, **overrides} for row in rows])
        self.pages = []

    def document(self, path):
        return SimpleNamespace(id=path.rsplit('/', 1)[-1], get=lambda **_: SimpleNamespace(exists=False))

    def get_all(self, refs, **_kwargs):
        by_id = {row['memory_id']: row for row in self.rows}
        return [
            SimpleNamespace(id=ref.id, exists=ref.id in by_id, to_dict=lambda row=by_id.get(ref.id): row)
            for ref in refs
        ]


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(atom_keyword_index, 'user_allows_atom_keyword_index', lambda *a, **k: True)
    monkeypatch.setattr(atom_keyword_index, '_recall_memory_ids', lambda *a, **k: [])
    monkeypatch.setattr(canonical_memory_adapter, 'indexed_list_reads_enabled', lambda: False)
    monkeypatch.setattr(memory_service.memories_db, 'recent_search_memories', lambda *a, **k: [])
    monkeypatch.setattr(memory_service, 'visible_records', lambda _uid, records, **_: records)
    monkeypatch.setattr(read_resilience._retry_allowance, 'take', lambda: True)
    monkeypatch.setattr(memory_text, 'clock_for_uid', lambda _uid: SimpleNamespace())
    monkeypatch.setattr(memory_text, 'format_date', lambda *_: 'a date')


def _search(store, query, limit=5):
    hits = canonical_memory_adapter.search_canonical_memories(
        UID, query, limit=limit, db_client=store, vector_query=lambda *a, **k: SimpleNamespace(hits=[])
    )
    return [hit['content'] for hit in hits]


def _filler(count):
    return [f'Filler note number {at} about gardening' for at in range(count)]


def test_a_memory_older_than_the_newest_hundred_is_found():
    store = _Store(['The locker code is 4471', *_filler(400)])

    assert _search(store, 'locker code') == ['The locker code is 4471']
    assert store.reads == 401


def test_a_question_that_shares_only_some_words_still_finds_the_memory_and_more_words_rank_first():
    store = _Store(['The dentist is Dr Kimura on Elm Street', 'The dentist phone number is 555-0100', *_filler(150)])

    assert _search(store, 'What is the phone number of my dentist?') == ['The dentist phone number is 555-0100']
    assert _search(store, 'dentist address') == [
        'The dentist phone number is 555-0100',
        'The dentist is Dr Kimura on Elm Street',
    ]


@pytest.mark.parametrize(
    'query, content',
    [
        ('我的护照放在哪里', '护照在书房的抽屉里'),
        ('我女儿的学校老师叫什么名字', '女儿的老师是李老师'),
        ('パスポートはどこですか', 'パスポートは引き出しの中'),
        ('犬の名前は何ですか', '飼い犬はポチという名前'),
        ('いぬのなまえはなんですか', 'いぬのなまえはポチ'),
        ('여권 어디 있나요', '여권은 책상 서랍에 있다'),
    ],
)
def test_languages_written_without_spaces(query, content):
    others = ['明日は歯医者に行く', '会议在下午三点', 'ねこはソファで寝ている', '회의는 세 시에 시작한다']

    assert _search(_Store([content, *others * 40]), query)[:1] == [content]


def test_the_scan_is_bounded_and_a_cut_short_scan_is_never_an_absence():
    store = _Store(['The locker code is 4471', *_filler(1500)])

    with track_search_coverage() as coverage:
        assert _search(store, 'locker code') == []

    assert store.reads == recent_word_candidates.RECENT_SCAN_LIMIT == 1000
    assert coverage.complete is False


def test_the_scan_stops_early_once_older_rows_cannot_rank_higher():
    store = _Store(['Tea with Ana'] * 1200)

    with track_search_coverage() as coverage:
        assert len(_search(store, 'tea ana')) == 5

    assert store.reads == 100
    assert coverage.complete is True


def test_the_scan_stops_at_its_deadline(monkeypatch):
    monkeypatch.setattr(recent_word_candidates, 'RECENT_SCAN_SECONDS', 0.0)
    store = _Store(['The locker code is 4471'])

    with track_search_coverage() as coverage:
        assert _search(store, 'locker code') == []

    assert (store.reads, coverage.complete) == (0, False)


@pytest.mark.parametrize('stored, answer', [(1500, "Couldn't look at everything"), (20, 'No memories found')])
def test_the_tool_says_it_could_not_look_only_when_that_is_so(monkeypatch, stored, answer):
    monkeypatch.setattr(memory_text, 'firestore_db', _Store(_filler(stored)))

    text = memory_text.search_memories_text(UID, 'locker code')

    assert text.startswith(answer)
    assert ('No memories found' in text) == (answer == 'No memories found')


def test_a_failed_index_is_never_an_absence(monkeypatch):
    def down(*_args, **_kwargs):
        raise ConnectionError('connection refused')

    monkeypatch.setenv('TYPESENSE_HOST', 'index.invalid')
    monkeypatch.setattr(atom_keyword_index, '_recall_memory_ids', down)
    monkeypatch.setattr(memory_text, 'firestore_db', _Store(['Likes oolong tea', *_filler(20)]))

    assert memory_text.search_memories_text(UID, 'locker code').startswith("Couldn't look at everything")
    found = memory_text.search_memories_text(UID, 'oolong tea')
    assert 'Likes oolong tea' in found and coverage_mod.INCOMPLETE_RESULTS_NOTE in found


def test_a_deployment_without_an_index_can_still_report_absence(monkeypatch):
    monkeypatch.delenv('TYPESENSE_HOST', raising=False)
    monkeypatch.delenv('TYPESENSE_API_KEY', raising=False)
    monkeypatch.setattr(memory_text, 'firestore_db', _Store(_filler(20)))
    assert memory_text.search_memories_text(UID, 'locker code').startswith('No memories found')

    monkeypatch.setattr(memory_text, 'firestore_db', _Store(_filler(1500)))
    assert memory_text.search_memories_text(UID, 'locker code').startswith("Couldn't look at everything")


@pytest.mark.parametrize('stored, whole_search', [([], True), (_filler(1500), False)])
def test_the_assistant_tool_says_when_the_rows_it_returns_are_not_the_whole_search(monkeypatch, stored, whole_search):
    from utils.mcp_server.handlers import memories as handler

    monkeypatch.setattr(handler, 'db', _Store([*stored, 'The locker is blue']))
    result = handler.search_memories_core(UID, 'locker code', limit=5)

    assert [row['content'] for row in result['memories']] == ['The locker is blue']
    assert ("Couldn't look at everything" in result.get('message', '')) is not whole_search


def _counted(name, **labels):
    return REGISTRY.get_sample_value(name, {'route': 'recent-memory-words', **labels}) or 0.0


@pytest.mark.parametrize('stored, outcome', [(400, 'complete'), (1500, 'truncated')])
def test_the_documents_a_scan_reads_are_counted_under_its_route(stored, outcome):
    documents = _counted('list_read_documents_total')
    requests = _counted('list_read_requests_total', outcome=outcome)
    store = _Store(_filler(stored))

    _search(store, 'locker code')

    assert _counted('list_read_documents_total') - documents == store.reads == min(stored, 1000)
    assert _counted('list_read_requests_total', outcome=outcome) - requests == 1


class _SlowPages:
    """Each page takes ``page_seconds``, or its RPC timeout if that is shorter, as the real client does."""

    def __init__(self, query, page_seconds, timeouts):
        self._query, self._seconds, self._timeouts = query, page_seconds, timeouts

    def __getattr__(self, name):
        return lambda *args, **kwargs: _SlowPages(
            getattr(self._query, name)(*args, **kwargs), self._seconds, self._timeouts
        )

    def document(self, doc_id):
        return self._query.document(doc_id)

    def stream(self, *, timeout, retry):
        self._timeouts.append(timeout)
        time.sleep(min(timeout, self._seconds))
        if timeout < self._seconds:
            raise DeadlineExceeded('slow database')
        return self._query.stream(timeout=timeout, retry=retry)


def test_a_slow_database_cannot_hold_a_search_past_the_limit(monkeypatch):
    monkeypatch.setattr(recent_word_candidates, 'RECENT_SCAN_SECONDS', 0.5)
    store = _Store(['The locker code is 4471', *_filler(1500), 'The locker is blue'])
    timeouts = []
    fast = store.collection
    monkeypatch.setattr(store, 'collection', lambda path: _SlowPages(fast(path), 0.3, timeouts), raising=False)
    documents = _counted('list_read_documents_total')

    started = time.monotonic()
    with track_search_coverage() as coverage:
        found = _search(store, 'locker code')

    assert time.monotonic() - started < 1.5
    # The second page gets only what the first one left, and what was found by then is kept.
    assert len(timeouts) == 2 and timeouts[1] <= 0.2 < timeouts[0] <= 0.5
    assert found == ['The locker is blue'] and coverage.complete is False
    assert _counted('list_read_documents_total') - documents == 100


def test_another_accounts_row_is_refused():
    with pytest.raises(ValueError, match='uid mismatch'):
        _search(_Store(['The locker code is 4471'], uid='someone-else'), 'locker code')


@pytest.mark.parametrize(
    'hidden',
    [
        {'status': 'tombstoned'},
        {'status': 'superseded'},
        {'status': 'hidden'},
        {'tier': 'archive', 'expires_at': None},
        {'source_state': 'tombstoned'},
        {'processing_state': 'pending'},
        {'sensitivity_labels': ['financial']},
        {'promotion': {'user_review': False}},
        {'promotion': {'is_locked': True}},
    ],
    ids=lambda changes: '-'.join(f'{key}={value}' for key, value in changes.items() if value)[:50],
)
def test_a_memory_the_reader_may_not_see_is_never_returned(hidden):
    store = _Store(['The locker code is 4471', *_filler(400)])
    assert [hit.memory.content for hit in _service_search(store)] == ['The locker code is 4471']

    store.rows[0].update(hidden)
    assert _service_search(store) == []


def _service_search(store):
    return memory_service.MemoryService(db_client=store).search(UID, 'locker code')


def _summary_account(monkeypatch):
    from database import vector_db

    monkeypatch.setattr(vector_db, 'query_memory_vector_candidates', lambda *a, **k: SimpleNamespace(hits=[]))
    return _Store(['The locker code is 4471', *_filler(1500)])


def test_a_conversation_summary_never_scans_memories(monkeypatch):
    """Summaries search on every conversation; ``vector_only`` and ``owner_summary`` keep them off this scan."""
    from database import _client
    from utils.summary_context import composer_context

    store = _summary_account(monkeypatch)
    monkeypatch.setattr(_client, 'db', store)
    summary = {'structured': {'title': 'Locker code', 'overview': 'Locker code for the gym'}, 'transcript_segments': []}
    assert composer_context.retrieval_queries([summary])

    composer_context._search_memories(
        UID, [summary], budget=ListReadBudget.for_request(None, route='summary-test', seconds=20)
    )
    assert store.reads == 0

    _service_search(store)  # The same account and words from a person's own search do scan.
    assert store.reads == 1000


@pytest.mark.asyncio
async def test_the_notes_agent_reads_only_the_newest_page(monkeypatch):
    """It writes conversation summaries too, and searches as the owner rather than through the composer."""
    from utils.agent_capabilities import search as agent_search
    from utils.conversations.notes_agent_tools import NotesToolbox

    store = _summary_account(monkeypatch)
    monkeypatch.setattr(agent_search, 'MemoryService', lambda: memory_service.MemoryService(db_client=store))
    now = datetime.now(timezone.utc)
    toolbox = NotesToolbox(uid=UID, conversation_id='c1', started_at=now, finished_at=now)

    assert await toolbox.search_memories('locker code') == {'memories': []}
    assert store.reads == 100

    _service_search(store)  # The limit ends with the notes search.
    assert store.reads == 1100
