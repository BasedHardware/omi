"""Empty-pool proof preserves legacy task eligibility and Pinecone ordering."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from database import action_items as items
from database import action_item_dedup as dedup
from database import candidates
from database.conversation_markers import ConversationMarkersUnavailable
from database.pinecone_provider_errors import ActionItemQueryThrottled
from testing.import_isolation import load_module_fresh, stub_modules
from tests.unit.test_candidate_lifecycle import _no_outbound_reminders, create_record, fake_db  # noqa: F401

NOW = datetime(2026, 11, 3, tzinfo=timezone.utc)
CUTOFF = NOW - timedelta(days=7)


class Query:
    """Immutable query fake: ordered cursor excludes absent fields, includes strings."""

    def __init__(self, rows, reads, field=None, cutoff=None, fields=None, cap=None):
        self.rows, self.reads = rows, reads
        self.field, self.cutoff, self.fields, self.cap = field, cutoff, fields, cap

    def collection(self, name):
        assert name in ('users', 'action_items')
        return self

    def document(self, uid):
        assert uid == 'owner'
        return self

    def order_by(self, field):
        return Query(self.rows, self.reads, field)

    def start_at(self, bound):
        assert set(bound) == {self.field}
        return Query(self.rows, self.reads, self.field, bound[self.field])

    def select(self, fields):
        return Query(self.rows, self.reads, self.field, self.cutoff, fields)

    def limit(self, cap):
        return Query(self.rows, self.reads, self.field, self.cutoff, self.fields, cap)

    def stream(self, *, timeout, retry):
        assert timeout == 2
        assert retry is dedup.FIRESTORE_NO_RETRY
        assert self.cap == 8
        assert set(self.fields) == {'completed', 'status', 'conversation_id', 'updated_at', 'created_at'}
        matches = [
            row
            for row in self.rows
            if isinstance(row.get(self.field), str)
            or (isinstance(row.get(self.field), datetime) and row[self.field] >= self.cutoff)
        ][: self.cap]
        self.reads.append((self.field, len(matches)))
        return [
            SimpleNamespace(id=str(i), to_dict=lambda row=row: {k: v for k, v in row.items() if k in self.fields})
            for i, row in enumerate(matches)
        ]


def probe(rows, excluded=None):
    reads = []
    result = dedup.probe_recent_dedup_ids('owner', CUTOFF, excluded or set(), firestore_client=Query(rows, reads))
    return result, reads


@pytest.mark.parametrize(
    'rows',
    [
        [],
        [{'completed': True, 'updated_at': NOW}],
        [{'completed': False, 'updated_at': CUTOFF - timedelta(seconds=1)}],
        [{'completed': False}],
        [{'status': 'completed', 'completed': None, 'created_at': NOW}],
        [{'completed': False, 'updated_at': CUTOFF - timedelta(days=1), 'created_at': NOW}],
    ],
)
def test_no_eligible_items_proves_empty(rows):
    result, reads = probe(rows)
    assert result == []
    assert len(reads) == 2


@pytest.mark.parametrize(
    'row',
    [
        {'completed': False, 'updated_at': NOW},
        {'completed': False, 'created_at': NOW},
        {'created_at': NOW},
        {'completed': None, 'created_at': NOW},
        {'updated_at': None, 'created_at': NOW},
        {'created_at': NOW.isoformat()},
        {'updated_at': NOW.isoformat()},
        {'updated_at': 'malformed', 'created_at': NOW},
        {'updated_at': CUTOFF},
    ],
)
def test_recent_open_and_legacy_rows_keep_pinecone(row):
    assert probe([row])[0] == ['0']


def test_excluded_conversations_and_merge_sources():
    rows = [{'created_at': NOW, 'conversation_id': cid} for cid in ('current', 'source')]
    assert probe(rows, {'current', 'source'})[0] == []
    assert probe(rows + [{'created_at': NOW, 'conversation_id': 'other'}], {'current', 'source'})[0] == ['0', '1', '2']


def test_scan_exhaustion_is_inconclusive_and_bounded():
    result, reads = probe([{'completed': True, 'updated_at': NOW} for _ in range(100)])
    assert result == [str(i) for i in range(8)]
    assert reads == [('updated_at', 8)]


@pytest.fixture(scope='module')
def context():
    vector = ModuleType('database.vector_db')
    vector.find_similar_action_items = Mock()
    with stub_modules({'database.vector_db': vector}):
        yield load_module_fresh(
            'notes_task_context_test',
            str(Path(__file__).resolve().parents[2] / 'utils/conversations/notes_task_context.py'),
        )


@pytest.fixture
def flow(context, monkeypatch):
    pinecone = Mock(return_value=[{'action_item_id': 'task', 'score': 0.9}])
    hydrate = Mock(return_value=[{'id': 'task', 'created_at': datetime.now(timezone.utc)}])
    monkeypatch.setattr(context, 'find_similar_action_items', pinecone)
    monkeypatch.setattr(items, 'get_action_items_by_ids', hydrate)
    monkeypatch.setattr(context, 'deleted_ids', lambda uid, ids: set())
    return context, pinecone, hydrate


def test_empty_pool_skips_pinecone_and_hydration(flow, monkeypatch):
    context, pinecone, hydrate = flow
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', lambda *a: [])
    assert context.fetch_dedup_candidates_for_query('owner', 'query') == []
    pinecone.assert_not_called()
    hydrate.assert_not_called()


def test_nonempty_pool_keeps_existing_query_and_order(flow, monkeypatch):
    context, pinecone, hydrate = flow
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', lambda *a: ['task'])
    result = context.fetch_dedup_candidates_for_query('owner', 'query')
    assert result == hydrate.return_value
    pinecone.assert_called_once_with('owner', 'query', threshold=0.6, limit=10)


def test_probe_error_retains_pinecone(flow, monkeypatch):
    context, pinecone, hydrate = flow
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', Mock(side_effect=RuntimeError('unavailable')))
    fallback = Mock()
    monkeypatch.setattr(context, 'record_fallback', fallback)
    assert context.fetch_dedup_candidates_for_query('owner', 'query') == hydrate.return_value
    pinecone.assert_called_once()
    assert fallback.call_args.kwargs['to_mode'] == 'pinecone'


def test_exclusions_reach_probe_and_hydrated_filter(flow, monkeypatch):
    context, _, hydrate = flow
    check = Mock(return_value=['task'])
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', check)
    conversation = SimpleNamespace(
        id='current', external_data={'merge_metadata': {'source_conversation_ids': ['source']}}
    )
    now = datetime.now(timezone.utc)
    hydrate.return_value = [{'conversation_id': cid, 'created_at': now} for cid in ('current', 'source', 'other')]
    assert context.fetch_dedup_candidates_for_query('owner', 'query', conversation) == [hydrate.return_value[-1]]
    assert check.call_args.args[2] == {'current', 'source'}


def test_blank_query_reads_nothing(flow, monkeypatch):
    context, pinecone, _ = flow
    check = Mock()
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', check)
    assert context.fetch_dedup_candidates_for_query('owner', '  ') == []
    check.assert_not_called()
    pinecone.assert_not_called()


def test_throttle_uses_one_fresh_owner_batch_and_only_mentioned_open_tasks(flow, monkeypatch):
    context, pinecone, hydrate = flow
    pinecone.side_effect = ActionItemQueryThrottled
    fallback = Mock()
    monkeypatch.setattr(context, 'record_fallback', fallback)
    now = datetime.now(timezone.utc)
    rows = [
        {'created_at': now, 'description': 'Buy milk', **extra}
        for extra in (
            {'conversation_id': 'current'},
            {'conversation_id': 'source'},
            {'completed': True},
            {'deleted': True},
            {'is_locked': True},
            {'updated_at': now - timedelta(days=8)},
            {'description': 'Buy mil'},
            {'created_at': now.isoformat()},
        )
    ]
    client = Mock()
    tasks = client.collection.return_value.document.return_value.collection.return_value
    tasks.document.side_effect = lambda key: key
    tasks.order_by.side_effect = Query(rows, []).order_by
    client.get_all.return_value = [SimpleNamespace(exists=True, to_dict=lambda row=row: row) for row in rows]
    monkeypatch.setattr(dedup, 'get_firestore_client', lambda: client)
    conversation = SimpleNamespace(
        id='current', external_data={'merge_metadata': {'source_conversation_ids': ['source']}}
    )

    assert context.fetch_dedup_candidates_for_query('owner', 'Please buy MILK.', conversation) == [
        {'description': 'Buy milk'}
    ]
    pinecone.assert_called_once()
    hydrate.assert_not_called()
    client.collection.return_value.document.assert_called_with('owner')
    client.get_all.assert_called_once()
    args, kwargs = client.get_all.call_args
    assert args[0] == [str(i) for i in range(8)]
    assert kwargs['timeout'] == 1 and kwargs['retry'] is dedup.FIRESTORE_NO_RETRY
    assert {
        'description',
        'deleted',
        'is_locked',
        'conversation_id',
        'completed',
        'status',
        'updated_at',
        'created_at',
        'source_conversation_ids',
        'provenance',
    } == set(kwargs['field_paths'])
    fallback.assert_called_once_with(
        component='conversation_notes',
        from_mode='pinecone',
        to_mode='dedup_probe',
        reason='provider_429',
        outcome='degraded',
    )


@pytest.mark.parametrize(
    'rows',
    [
        [],
        [{'description': 'Buy flowers'}],
        [{'description': 'milk'}],
        [{'description': 'Buy milk', 'status': 'cancelled'}],
        [{'description': 'Buy milk', 'status': 'superseded'}],
        TimeoutError(),
    ],
)
def test_throttle_without_relevant_context_fails_open_once(flow, monkeypatch, rows):
    context, pinecone, hydrate = flow
    pinecone.side_effect = ActionItemQueryThrottled
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', lambda *a: ['task'])
    read = (
        Mock(side_effect=rows)
        if isinstance(rows, Exception)
        else Mock(return_value=[dict(row, created_at=datetime.now(timezone.utc)) for row in rows])
    )
    monkeypatch.setattr(context, 'read_dedup_probe_items', read)
    fallback = Mock()
    monkeypatch.setattr(context, 'record_fallback', fallback)
    assert context.fetch_dedup_candidates_for_query('owner', 'Buy milk') == []
    pinecone.assert_called_once()
    hydrate.assert_not_called()
    read.assert_called_once_with('owner', ['task'])
    assert fallback.call_args.kwargs['to_mode'] == 'none'


def test_empty_vector_result_does_not_expand_into_recent_tasks(flow, monkeypatch):
    context, pinecone, hydrate = flow
    pinecone.return_value = []
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', lambda *a: ['task'])
    read = Mock()
    monkeypatch.setattr(context, 'read_dedup_probe_items', read)
    assert context.fetch_dedup_candidates_for_query('owner', 'Buy milk') == []
    read.assert_not_called()
    hydrate.assert_not_called()


def test_failed_probe_and_throttle_do_not_scan_or_retry(flow, monkeypatch):
    context, pinecone, hydrate = flow
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', Mock(side_effect=TimeoutError()))
    client = Mock()
    monkeypatch.setattr(dedup, 'get_firestore_client', client)
    pinecone.side_effect = ActionItemQueryThrottled
    assert context.fetch_dedup_candidates_for_query('owner', 'Buy milk') == []
    pinecone.assert_called_once()
    client.assert_not_called()
    hydrate.assert_not_called()


TEXT = 'We talked about the zebra blanket today'


def _with_deleted_source(flow, monkeypatch, path, gone):
    """Four open tasks that every path finds: of a living conversation, of ``gone`` ones, and one typed by hand."""
    context, pinecone, hydrate = flow
    now = datetime.now(timezone.utc)
    rows = [
        {'id': 'living', 'conversation_id': 'here'},
        {'id': 'of the deleted', 'conversation_id': 'gone'},
        {'id': 'also of the deleted', 'conversation_id': 'here', 'source_conversation_ids': ['gone']},
        {'id': 'by hand'},
    ]
    rows = [{**row, 'description': 'the zebra blanket', 'created_at': now} for row in rows]
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', lambda *a: [row['id'] for row in rows])
    monkeypatch.setattr(context, 'deleted_ids', gone)
    monkeypatch.setattr(context, 'read_dedup_probe_items', lambda *a: rows)
    monkeypatch.setattr(items, 'get_action_items', lambda *a, **kw: rows)
    hydrate.return_value = rows
    monkeypatch.setattr(context, 'pinecone_enabled', lambda: path != 'words')
    if path == 'throttled':
        pinecone.side_effect = ActionItemQueryThrottled
    return context


@pytest.mark.parametrize('path', ['vectors', 'words', 'throttled'])
def test_the_tasks_of_a_deleted_conversation_stay_out_of_new_notes(flow, monkeypatch, path):
    asked = Mock(return_value={'gone'})
    context = _with_deleted_source(flow, monkeypatch, path, asked)
    found = context.fetch_dedup_candidates_for_query('owner', TEXT)
    assert len(found) == 2
    if path != 'throttled':  # which passes on the words alone
        assert {item['id'] for item in found} == {'living', 'by hand'}
    asked.assert_called_once_with('owner', {'here', 'gone'})


@pytest.mark.parametrize('path', ['vectors', 'words', 'throttled'])
def test_without_the_deletion_markers_no_task_is_used(flow, monkeypatch, path):
    context = _with_deleted_source(flow, monkeypatch, path, Mock(side_effect=ConversationMarkersUnavailable()))
    fallback = Mock()
    monkeypatch.setattr(context, 'record_fallback', fallback)
    assert context.fetch_dedup_candidates_for_query('owner', TEXT) == []
    assert fallback.call_args_list[0].kwargs['from_mode'] == 'deletion_markers'


def test_only_living_tasks_may_be_read_by_the_notes_agent(flow, monkeypatch):
    context = _with_deleted_source(flow, monkeypatch, 'vectors', Mock(return_value={'gone'}))
    assert context.living_tasks('owner', ['living', 'of the deleted']) == {'living', 'by hand'}
    assert context.living_tasks('owner', []) == set()


@pytest.mark.parametrize('path', ['vectors', 'words', 'throttled', 'search_tasks', 'past meeting'])
def test_a_task_accepted_from_a_suggestion_of_a_deleted_conversation_is_not_read(
    context, fake_db, monkeypatch, path  # noqa: F811
):
    candidate = create_record(fake_db).candidate_id  # suggested by conversation-1
    task_id = candidates.resolve_task_candidate('user-1', candidate, account_generation=3).task_id
    task = fake_db.rows[('users', 'user-1', 'action_items', task_id)]
    assert task['provenance'][0]['id'] == 'conversation-1' and not task.get('conversation_id')
    gone = set()

    def projected(fields):
        return {'id': task_id, **{name: value for name, value in task.items() if name in fields}}

    client = Mock()
    client.get_all.side_effect = lambda refs, field_paths, **_kw: [
        SimpleNamespace(id=task_id, exists=True, to_dict=lambda: projected(field_paths))
    ]
    monkeypatch.setattr(dedup, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(context, 'deleted_ids', lambda uid, ids: gone & set(ids))
    monkeypatch.setattr(context, 'pinecone_enabled', lambda: path != 'words')
    monkeypatch.setattr(context, 'probe_recent_dedup_ids', lambda *a: [task_id])
    similar = Mock(return_value=[{'action_item_id': task_id, 'score': 0.9}])
    if path == 'throttled':
        similar.side_effect = ActionItemQueryThrottled
    monkeypatch.setattr(context, 'find_similar_action_items', similar)
    monkeypatch.setattr(items, 'get_action_items_by_ids', lambda *a: [dict(task)])
    monkeypatch.setattr(
        items,
        'get_action_items',
        lambda *a, extra_fields=(), **kw: [projected([*items.ACTION_ITEMS_LIST_SELECT_FIELDS, *extra_fields])],
    )

    def read():
        if path == 'search_tasks':
            return context.living_tasks('user-1', [task_id])
        if path == 'past meeting':
            return context.open_tasks_of('user-1', 'another', 5)
        return context.fetch_dedup_candidates_for_query('user-1', f'please {task["description"]} today')

    assert read()
    gone.add('conversation-1')
    assert not read()
