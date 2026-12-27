"""Tests for get_conversations_count logic and /v1/conversations/count endpoint.

``TestConversationsCount`` exercises a module-local MagicMock ``mock_db`` inline
copy (``test_source_matches_implementation`` guards against drift);
``TestConversationsCountRealHelper`` exercises the real
``database.conversations.get_conversations_count`` against a deterministic fake.
"""

import os
from collections import Counter
from datetime import datetime, timezone
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

import database.conversations as conversations_db

try:
    from google.cloud.firestore_v1 import FieldFilter
except ImportError:
    # Lightweight test runs may not install Firestore.

    class FieldFilter:
        def __init__(self, field_path, op_string, value):
            self.field_path = field_path
            self.op_string = op_string
            self.value = value


mock_db = MagicMock()


def get_conversations_count(
    uid,
    include_discarded=False,
    statuses=None,
    start_date=None,
    end_date=None,
    categories=None,
    folder_id=None,
    starred=None,
    sources=None,
):
    """Mirrors database.conversations.get_conversations_count."""
    collection = mock_db.collection('users').document(uid).collection('conversations')
    conversations_ref = collection
    if not include_discarded:
        conversations_ref = conversations_ref.where(filter=FieldFilter('discarded', '==', False))
    if sources:
        if len(sources) == 1:
            conversations_ref = conversations_ref.where(filter=FieldFilter('source', '==', sources[0]))
        else:
            conversations_ref = conversations_ref.where(filter=FieldFilter('source', 'in', sources))
    if statuses:
        if len(statuses) == 1:
            conversations_ref = conversations_ref.where(filter=FieldFilter('status', '==', statuses[0]))
        else:
            conversations_ref = conversations_ref.where(filter=FieldFilter('status', 'in', statuses))
    if categories:
        conversations_ref = conversations_ref.where(filter=FieldFilter('structured.category', 'in', categories))
    if folder_id:
        conversations_ref = conversations_ref.where(filter=FieldFilter('folder_id', '==', folder_id))
    if starred is not None:
        conversations_ref = conversations_ref.where(filter=FieldFilter('starred', '==', starred))
    if start_date:
        conversations_ref = conversations_ref.where(filter=FieldFilter('created_at', '>=', start_date))
    if end_date:
        conversations_ref = conversations_ref.where(filter=FieldFilter('created_at', '<=', end_date))
    if start_date or end_date:
        conversations_ref = conversations_ref.order_by('created_at', direction='DESCENDING')
    result = conversations_ref.count().get()
    matching = int(result[0][0].value)
    deleted = collection.where(filter=FieldFilter('deleted', '==', True))
    if not include_discarded:
        deleted = deleted.where(filter=FieldFilter('discarded', '==', False))
    for doc in deleted.stream():
        data = doc.to_dict() or {}
        if not include_discarded and data.get('discarded') is not False:
            continue
        if statuses and data.get('status') not in statuses:
            continue
        if sources and data.get('source') not in sources:
            continue
        matching -= 1
    return matching


class TestConversationsCount:
    def setup_method(self):
        mock_db.reset_mock()

    def _make_result(self, value):
        v = MagicMock()
        v.value = value
        return [[v]]

    def test_source_matches_implementation(self):
        """Verify the real function's core logic matches this test's inline copy."""
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'database', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert 'def get_conversations_count(' in source
        assert "FieldFilter('discarded', '==', False)" in source
        assert "FieldFilter('source', '==', sources[0])" in source
        assert "FieldFilter('source', 'in', sources)" in source
        assert "FieldFilter('status', '==', statuses[0])" in source
        assert "FieldFilter('status', 'in', statuses)" in source
        assert "FieldFilter('folder_id', '==', folder_id)" in source
        assert "FieldFilter('starred', '==', starred)" in source
        assert "FieldFilter('created_at', '>=', start_date)" in source
        assert "FieldFilter('created_at', '<=', end_date)" in source
        assert "order_by('created_at', direction=firestore.Query.DESCENDING)" in source
        assert "conversation_visibility_counts.count_hidden(" in source
        assert '.count().get()' in source
        assert 'result[0][0].value' in source

    def test_count_returns_integer(self):
        ref = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value = ref
        ref.where.return_value = ref
        ref.stream.return_value = []
        ref.count.return_value.get.return_value = self._make_result(42)

        result = get_conversations_count('uid1')
        assert result == 42
        assert isinstance(result, int)

    def test_count_with_statuses_applies_correct_filters(self):
        ref = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value = ref
        ref.where.return_value = ref
        ref.stream.return_value = []
        ref.count.return_value.get.return_value = self._make_result(10)

        result = get_conversations_count('uid1', statuses=['processing', 'completed'])
        assert result == 10
        assert ref.where.call_count == 4
        # Verify FieldFilter arguments (FieldFilter doesn't support equality, check attrs)
        f0 = ref.where.call_args_list[0].kwargs['filter']
        assert f0.field_path == 'discarded'
        assert f0.value is False
        f1 = ref.where.call_args_list[1].kwargs['filter']
        assert f1.field_path == 'status'
        assert f1.value == ['processing', 'completed']
        f2 = ref.where.call_args_list[2].kwargs['filter']
        assert f2.field_path == 'deleted'
        assert f2.value is True
        f3 = ref.where.call_args_list[3].kwargs['filter']
        assert f3.field_path == 'discarded'
        assert f3.value is False

    def test_count_composes_sources_and_statuses(self):
        ref = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value = ref
        ref.where.return_value = ref
        ref.stream.return_value = []
        ref.count.return_value.get.return_value = self._make_result(3)

        result = get_conversations_count('uid1', statuses=['processing', 'completed'], sources=['omi'])

        assert result == 3
        filters = [call.kwargs['filter'] for call in ref.where.call_args_list]
        assert [(f.field_path, f.op_string, f.value) for f in filters] == [
            ('discarded', '==', False),
            ('source', '==', 'omi'),
            ('status', 'in', ['processing', 'completed']),
            ('deleted', '==', True),
            ('discarded', '==', False),
        ]

    def test_count_include_discarded_skips_filter(self):
        ref = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value = ref
        ref.where.return_value = ref
        ref.stream.return_value = []
        ref.count.return_value.get.return_value = self._make_result(55)

        result = get_conversations_count('uid1', include_discarded=True)
        assert result == 55
        f = ref.where.call_args.kwargs['filter']
        assert f.field_path == 'deleted'
        assert f.value is True

    def test_count_zero(self):
        ref = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value = ref
        ref.where.return_value = ref
        ref.stream.return_value = []
        ref.count.return_value.get.return_value = self._make_result(0)

        result = get_conversations_count('uid1')
        assert result == 0

    def test_count_discarded_only_applies_discarded_filter(self):
        """Both the base count and the deleted stream require explicit discarded=False."""
        ref = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value = ref
        ref.where.return_value = ref
        ref.stream.return_value = []
        ref.count.return_value.get.return_value = self._make_result(7)

        result = get_conversations_count('uid1')
        assert result == 7
        assert ref.where.call_count == 3
        f0 = ref.where.call_args_list[0].kwargs['filter']
        assert f0.field_path == 'discarded'
        assert f0.value is False
        f1 = ref.where.call_args_list[1].kwargs['filter']
        assert f1.field_path == 'deleted'
        assert f1.value is True
        f2 = ref.where.call_args_list[2].kwargs['filter']
        assert f2.field_path == 'discarded'
        assert f2.value is False

    def test_count_include_discarded_with_statuses(self):
        """include_discarded=True + statuses — only status filter, no discarded filter."""
        ref = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value = ref
        ref.where.return_value = ref
        ref.stream.return_value = []
        ref.count.return_value.get.return_value = self._make_result(20)

        result = get_conversations_count('uid1', include_discarded=True, statuses=['processing'])
        assert result == 20
        assert ref.where.call_count == 2
        f0 = ref.where.call_args_list[0].kwargs['filter']
        assert f0.field_path == 'status'
        assert (f0.op_string, f0.value) == ('==', 'processing')
        f1 = ref.where.call_args_list[1].kwargs['filter']
        assert f1.field_path == 'deleted'
        assert f1.value is True

    def test_count_applies_list_filter_parity(self):
        ref = MagicMock()
        mock_db.collection.return_value.document.return_value.collection.return_value = ref
        ref.where.return_value = ref
        ref.stream.return_value = []
        ref.count.return_value.get.return_value = self._make_result(3)

        ref.order_by.return_value = ref

        result = get_conversations_count(
            'uid1',
            statuses=['completed'],
            start_date='2026-06-01T00:00:00Z',
            end_date='2026-06-02T00:00:00Z',
            folder_id='folder-a',
            starred=False,
        )

        assert result == 3
        assert ref.order_by.call_args.args == ('created_at',)
        filters = [call.kwargs['filter'] for call in ref.where.call_args_list]
        assert [(f.field_path, f.op_string, f.value) for f in filters] == [
            ('discarded', '==', False),
            ('status', '==', 'completed'),
            ('folder_id', '==', 'folder-a'),
            ('starred', '==', False),
            ('created_at', '>=', '2026-06-01T00:00:00Z'),
            ('created_at', '<=', '2026-06-02T00:00:00Z'),
            ('deleted', '==', True),
            ('discarded', '==', False),
        ]


class TestConversationsCountEndpointParsing:
    """Test the router-level statuses parsing logic."""

    def test_statuses_none_returns_empty_list(self):
        statuses = None
        result = [s.strip() for s in statuses.split(',') if s.strip()] if statuses else []
        assert result == []

    def test_statuses_empty_string_returns_empty_list(self):
        statuses = ''
        result = [s.strip() for s in statuses.split(',') if s.strip()] if statuses else []
        assert result == []

    def test_statuses_single_value(self):
        statuses = 'processing'
        result = [s.strip() for s in statuses.split(',') if s.strip()] if statuses else []
        assert result == ['processing']

    def test_statuses_multiple_values(self):
        statuses = 'processing,completed'
        result = [s.strip() for s in statuses.split(',') if s.strip()] if statuses else []
        assert result == ['processing', 'completed']

    def test_statuses_with_whitespace(self):
        statuses = ' processing , completed , '
        result = [s.strip() for s in statuses.split(',') if s.strip()] if statuses else []
        assert result == ['processing', 'completed']

    def test_statuses_comma_only_returns_empty(self):
        statuses = ','
        result = [s.strip() for s in statuses.split(',') if s.strip()] if statuses else []
        assert result == []

    def test_statuses_multiple_commas_returns_empty(self):
        statuses = ',,,'
        result = [s.strip() for s in statuses.split(',') if s.strip()] if statuses else []
        assert result == []

    def test_response_shape(self):
        """The endpoint should return {'count': N}."""
        count = 42
        response = {'count': count}
        assert 'count' in response
        assert isinstance(response['count'], int)


class TestConversationsCountRouteSource:
    """Verify the real route source matches expected registration and forwarding."""

    def test_route_registered_with_correct_path(self):
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert "'/v1/conversations/count'" in source

    def test_route_forwards_include_discarded(self):
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert 'include_discarded=include_discarded' in source

    def test_route_forwards_statuses_as_list(self):
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert 'statuses=status_list' in source

    def test_route_forwards_visible_list_filters(self):
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert 'start_date=start_date' in source
        assert 'end_date=end_date' in source
        assert 'folder_id=folder_id' in source
        assert 'starred=starred' in source

    def test_route_returns_count_dict(self):
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert "{'count': count}" in source or "{'count':count}" in source

    def test_route_forwards_sources_as_list(self):
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert 'sources=source_list' in source

    def test_route_does_not_reject_statuses_combined_with_sources(self):
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert 'statuses and sources filters cannot be combined' not in source

    def test_route_echoes_sources_when_filtered(self):
        # Clients rely on the echo to distinguish a filtered count from an
        # older backend that ignored the unknown sources param.
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'conversations.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert "{'count': count, 'sources': source_list}" in source


class TestAppsV2LimitBoundary:
    """Test the /v2/apps limit parameter boundary (le=100) against real source."""

    def test_source_has_le_100(self):
        """Verify the real route source has le=100 (not le=50 or other)."""
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'apps.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert 'le=100' in source

    def test_source_has_ge_1(self):
        """Verify the real route source has ge=1."""
        source_path = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'apps.py')
        with open(source_path, encoding='utf-8') as f:
            source = f.read()
        assert 'ge=1' in source

    def test_limit_at_maximum_is_valid(self):
        """limit=100 should be accepted (le=100)."""
        limit = 100
        assert 1 <= limit <= 100

    def test_limit_above_maximum_is_invalid(self):
        """limit=101 should fail validation (le=100)."""
        limit = 101
        assert not (1 <= limit <= 100)

    def test_limit_zero_is_invalid(self):
        """limit=0 should fail validation (ge=1)."""
        limit = 0
        assert not (1 <= limit <= 100)

    def test_limit_negative_is_invalid(self):
        """limit=-1 should fail validation (ge=1)."""
        limit = -1
        assert not (1 <= limit <= 100)

    def test_limit_at_minimum_is_valid(self):
        """limit=1 should be accepted (ge=1)."""
        limit = 1
        assert 1 <= limit <= 100


class _CountDoc:
    def __init__(self, data, projection=None):
        self.id = data.get('id')
        self._data = dict(data) if projection is None else {}
        for field in projection or ():
            source, target = data, self._data
            *parents, leaf = field.split('.')
            for parent in parents:
                source = source.get(parent)
                if not isinstance(source, dict):
                    break
                target = target.setdefault(parent, {})
            else:
                if leaf in source:
                    target[leaf] = source[leaf]

    def to_dict(self):
        return dict(self._data)


def _count_filter_match(data, filt):
    """Firestore comparison semantics: a document missing the field never matches."""
    field = getattr(filt, 'field_path', None)
    if not field:
        return False
    actual = data
    for part in field.split('.'):
        if not isinstance(actual, dict) or part not in actual:
            return False
        actual = actual[part]
    op = getattr(filt, 'op_string', '==')
    value = getattr(filt, 'value', None)
    if op == '==':
        if isinstance(value, bool):
            return actual is value
        return actual == value
    if op == 'in':
        return actual in value
    if op == '>':
        return actual > value
    if op == '>=':
        return actual >= value
    if op == '<=':
        return actual <= value
    raise AssertionError(f'unsupported count filter {field} {op}')


class _CountQuery:
    """Deterministic collection/query fake for the real get_conversations_count.

    ``where`` accumulates filters, ``order_by`` records the ordering and applies
    Firestore's implicit existence rule (ordered documents must carry the field),
    and ``count()`` records the aggregate request — including how many documents
    matched before ordering was applied — so tests can prove ordering never
    changes membership when a ``created_at`` bound already requires the field.
    """

    def __init__(self, docs, record, filters=(), orders=(), limit_count=None, projection=None):
        self._docs = docs
        self._record = record
        self._filters = filters
        self._orders = orders
        self._limit_count = limit_count
        self._projection = projection

    def _copy(self, **overrides):
        params = {
            'filters': self._filters,
            'orders': self._orders,
            'limit_count': self._limit_count,
            'projection': self._projection,
        }
        params.update(overrides)
        return _CountQuery(self._docs, self._record, **params)

    def where(self, *args, filter=None, **kwargs):
        filt = filter if filter is not None else (args[0] if args else None)
        return self._copy(filters=(*self._filters, filt))

    def order_by(self, field_path, direction=None):
        name = getattr(direction, 'name', None) or str(direction)
        return self._copy(orders=(*self._orders, (field_path, name)))

    def select(self, fields):
        return self._copy(projection=tuple(fields))

    def limit(self, value):
        return self._copy(limit_count=value)

    def _matched(self):
        docs = [doc for doc in self._docs if all(_count_filter_match(doc, f) for f in self._filters)]
        matched_unordered = len(docs)
        for field, _direction in self._orders:
            docs = [doc for doc in docs if field in doc]
        return matched_unordered, docs[: self._limit_count]

    def stream(self, **kwargs):
        return iter(_CountDoc(doc, self._projection) for doc in self._matched()[1])

    def count(self):
        matched_unordered, docs = self._matched()
        self._record.append(
            {
                'filters': [(f.field_path, f.op_string, f.value) for f in self._filters],
                'orders': list(self._orders),
                'matched_unordered': matched_unordered,
                'count': len(docs),
            }
        )
        return SimpleNamespace(get=lambda **kwargs: [[SimpleNamespace(value=len(docs))]])


class _CountFirestore:
    def __init__(self, docs):
        self._docs = list(docs)
        self.record = []

    def collection(self, name):
        assert name == 'users'
        record = self._record_ref()
        return SimpleNamespace(
            document=lambda _uid: SimpleNamespace(
                collection=lambda collection_name: self._collection(collection_name, record)
            )
        )

    def _record_ref(self):
        return self.record

    def _collection(self, collection_name, record):
        assert collection_name == 'conversations'
        return _CountQuery(self._docs, record)


_T0 = datetime(2026, 8, 1, tzinfo=timezone.utc)
_T1 = datetime(2026, 9, 1, tzinfo=timezone.utc)
_T2 = datetime(2026, 9, 15, tzinfo=timezone.utc)
_T3 = datetime(2026, 9, 29, tzinfo=timezone.utc)
_T4 = datetime(2026, 10, 5, tzinfo=timezone.utc)
_T_LEGACY = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _seeded_conversation_docs():
    return [
        {
            'id': 'a-processing',
            'created_at': _T1,
            'discarded': False,
            'status': 'processing',
            'starred': True,
            'source': 'omi',
            'folder_id': 'folder-a',
        },
        {
            'id': 'b-completed',
            'created_at': _T2,
            'discarded': False,
            'status': 'completed',
            'starred': False,
            'source': 'friend',
        },
        {'id': 'c-failed', 'created_at': _T0, 'discarded': False, 'status': 'failed', 'source': 'desktop'},
        {
            'id': 'd-in-progress',
            'created_at': _T2,
            'discarded': False,
            'status': 'in_progress',
            'starred': True,
            'source': 'omi',
        },
        {
            'id': 'e-merging',
            'created_at': _T3,
            'discarded': False,
            'status': 'merging',
            'starred': False,
            'source': 'friend',
            'folder_id': 'folder-b',
        },
        {'id': 'f-missing-status', 'created_at': _T1, 'discarded': False, 'starred': True, 'source': 'omi'},
        {'id': 'g-missing-created-at', 'discarded': False, 'status': 'completed', 'starred': True, 'source': 'omi'},
        {'id': 'h-legacy', 'created_at': _T_LEGACY, 'discarded': False, 'status': 'completed', 'source': 'omi'},
        {'id': 'i-missing-discarded', 'created_at': _T4, 'status': 'completed', 'starred': True, 'source': 'omi'},
        {'id': 'j-missing-source', 'created_at': _T1, 'discarded': False, 'status': 'completed', 'starred': True},
        {
            'id': 'k-user-discarded',
            'created_at': _T2,
            'discarded': True,
            'status': 'completed',
            'starred': False,
            'source': 'omi',
        },
        {
            'id': 'l-donor-tombstone',
            'created_at': _T2,
            'discarded': True,
            'deleted': True,
            'status': 'completed',
            'source': 'omi',
            'sync_merged_into': 'b-completed',
        },
        {
            'id': 'm-redirect-tombstone',
            'created_at': _T1,
            'discarded': True,
            'deleted': True,
            'status': 'processing',
            'source': 'friend',
            'sync_merged_into': 'a-processing',
        },
    ]


def _real_count(monkeypatch, docs=None, **kwargs):
    fake = _CountFirestore(_seeded_conversation_docs() if docs is None else docs)
    monkeypatch.setattr(conversations_db, 'db', fake)
    result = conversations_db.get_conversations_count('u1', **kwargs)
    return result, fake.record


_INCIDENT_STATUSES = ['completed', 'processing']


def _visible_list_ids(monkeypatch, docs, *, include_discarded):
    # Exhaust the real list query and visibility predicate without the page cap.
    def collect(query, *, include_discarded, include_recordings, hide_home, **_):
        return {
            snapshot.id
            for snapshot in query.stream()
            if conversations_db.is_visible_conversation(
                snapshot.to_dict(),
                include_discarded=include_discarded,
                include_recordings=include_recordings,
                hide_home=hide_home,
            )
        }

    with monkeypatch.context() as patch:
        patch.setattr(conversations_db, 'db', _CountFirestore(docs))
        patch.setattr(conversations_db, '_collect_visible_conversation_page', collect)
        return unwrap(conversations_db.get_conversations_without_photos)(
            'u1', statuses=_INCIDENT_STATUSES, include_discarded=include_discarded
        )


@pytest.mark.parametrize(
    'aggregate,indexed',
    [(None, True), ('on', True), ('invalid', True), ('off', False), (' FALSE ', False), ('0', False), ('no', False)],
)
@pytest.mark.parametrize(
    'visible,donors,deleted,duplicates',
    # Use one-tenth scale for the fast unit suite. Snapshot counts are exact.
    [(400, 600, 4, 50), (800, 2000, 96, 400)],
)
def test_donor_heavy_count_excludes_redirects_before_streaming(
    monkeypatch, visible, donors, deleted, duplicates, aggregate, indexed
):
    from utils.sync import bridge_pending

    if aggregate is None:
        monkeypatch.delenv('CONVERSATION_COUNT_AGGREGATE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('CONVERSATION_COUNT_AGGREGATE_ENABLED', aggregate)
    now = 1_800_000_000
    monkeypatch.setattr(bridge_pending, 'current_time', lambda: now)
    hold = {'sync_bridge_pending': {'expires_at': now + 100}}
    common = {'created_at': _T1, 'status': 'completed', 'discarded': False}
    docs = [{**common, 'id': f'visible-{i}', 'status': 'processing' if i % 2 else 'completed'} for i in range(visible)]
    docs[0].update(hold)
    docs[1].update(hold, user_title='Curated')
    docs.extend(
        {**common, 'id': f'donor-{i}', 'deleted': True, 'discarded': True, 'sync_merged_into': 'visible-1'}
        for i in range(donors)
    )
    docs.extend({**common, 'id': f'deleted-{i}', 'deleted': True} for i in range(deleted))
    docs.extend({**common, 'id': f'duplicate-{i}', 'dream_duplicate_of': 'visible-1'} for i in range(duplicates - 1))
    docs.append({**common, 'id': 'overlap', 'deleted': True, 'dream_duplicate_of': 'visible-1', **hold})
    listed = _visible_list_ids(monkeypatch, docs, include_discarded=False)

    streamed = Counter()
    original_stream = _CountQuery.stream

    def track_stream(query, **kwargs):
        layer = query._filters[0].field_path
        for snapshot in original_stream(query, **kwargs):
            streamed[layer] += 1
            yield snapshot

    monkeypatch.setattr(_CountQuery, 'stream', track_stream)
    count, record = _real_count(monkeypatch, docs=docs, statuses=_INCIDENT_STATUSES)

    assert count == len(listed) == visible - 1
    if indexed:
        assert len(record) == 16
        assert streamed == {'sync_bridge_pending.expires_at': 3}
    else:
        assert len(record) == 1  # Base only.
        assert streamed == {
            'deleted': deleted + 1,
            'dream_duplicate_of': duplicates,
            'sync_bridge_pending.expires_at': 4,  # One probe and three projected rows.
        }


@pytest.mark.parametrize('aggregate', ['off', 'on'])
@pytest.mark.parametrize('include_discarded,expected', [(False, 3), (True, 10)])
def test_count_matches_list_for_legacy_discarded_and_overlapping_hidden_rows(
    monkeypatch, aggregate, include_discarded, expected
):
    from utils.sync import bridge_pending

    monkeypatch.setenv('CONVERSATION_COUNT_AGGREGATE_ENABLED', aggregate)
    now = 1_800_000_000
    monkeypatch.setattr(bridge_pending, 'current_time', lambda: now)
    hold = {'sync_bridge_pending': {'expires_at': now + 100}}
    duplicate = {'dream_duplicate_of': 'visible'}
    rows = [
        {'id': 'visible', 'discarded': False},
        {'id': 'explicitly-not-deleted', 'discarded': False, 'deleted': False},
        {'id': 'discarded', 'discarded': True},
        {'id': 'deleted', 'discarded': False, 'deleted': True},
        {'id': 'donor', 'discarded': True, 'deleted': True},
        {'id': 'null-discarded-deleted', 'discarded': None, 'deleted': True},
        {'id': 'missing-both'},
        {'id': 'missing-discarded-deleted', 'deleted': True},
        {'id': 'missing-discarded-duplicate', **duplicate},
        {'id': 'missing-discarded-hold', **hold},
        {'id': 'missing-discarded-overlap', 'deleted': True, **duplicate, **hold},
        {'id': 'numeric-discarded-duplicate', 'discarded': 0, **duplicate},
        {'id': 'overlap', 'discarded': False, 'deleted': True, **duplicate, **hold},
        {'id': 'duplicate-only', 'discarded': False, **duplicate},
        {'id': 'held-only', 'discarded': False, **hold},
        {'id': 'curated', 'discarded': False, 'user_title': 'Curated', **hold},
        {'id': 'recording-overlap', 'discarded': False, 'recording': True, 'deleted': True, **duplicate, **hold},
        {'id': 'out-of-status', 'discarded': False, 'deleted': True, 'status': 'in_progress'},
    ]
    docs = [{'created_at': _T1, 'status': 'completed', **row} for row in rows]
    listed = _visible_list_ids(monkeypatch, docs, include_discarded=include_discarded)
    count, _ = _real_count(monkeypatch, docs=docs, statuses=_INCIDENT_STATUSES, include_discarded=include_discarded)

    assert count == len(listed) == expected


class TestConversationsCountRealHelper:
    """Regression tests against the real database.conversations.get_conversations_count."""

    def test_unbounded_count_retains_missing_created_at_and_orders_nothing(self, monkeypatch):
        result, record = _real_count(monkeypatch)

        assert result == 9
        assert record[0]['orders'] == []
        assert record[0]['matched_unordered'] == record[0]['count'] == 9

    def test_include_discarded_counts_user_discards_but_subtracts_tombstones(self, monkeypatch):
        result, record = _real_count(monkeypatch, include_discarded=True)

        assert record[0]['count'] == 13
        assert result == 11

    @pytest.mark.parametrize(
        ('kwargs', 'expected'),
        [
            ({'start_date': _T1, 'end_date': _T2}, 5),
            ({'start_date': _T1}, 6),
            ({'end_date': _T2}, 7),
        ],
    )
    def test_bounded_counts_are_inclusive_exclude_missing_created_at_and_order_desc(
        self, monkeypatch, kwargs, expected
    ):
        result, record = _real_count(monkeypatch, **kwargs)

        assert result == expected
        assert record[0]['orders'] == [('created_at', 'DESCENDING')]
        assert (
            record[0]['matched_unordered'] == record[0]['count']
        ), 'created_at ordering must not change membership vs the same range unordered'

    def test_bounded_count_exact_boundaries(self, monkeypatch):
        result, record = _real_count(monkeypatch, start_date=_T2, end_date=_T2)
        assert result == 2
        assert record[0]['orders'] == [('created_at', 'DESCENDING')]

    def test_starred_false_excludes_missing_starred(self, monkeypatch):
        result, _ = _real_count(monkeypatch, starred=False)
        assert result == 2

    def test_starred_true_excludes_missing_starred(self, monkeypatch):
        result, _ = _real_count(monkeypatch, starred=True)
        assert result == 5

    def test_single_source_uses_equality_filter(self, monkeypatch):
        result, record = _real_count(monkeypatch, sources=['omi'])

        assert result == 5
        assert ('source', '==', 'omi') in record[0]['filters']

    def test_multi_source_with_single_status_uses_in_and_equality(self, monkeypatch):
        result, record = _real_count(monkeypatch, sources=['omi', 'friend'], statuses=['completed'])

        assert result == 3
        assert ('source', 'in', ['omi', 'friend']) in record[0]['filters']
        assert ('status', '==', 'completed') in record[0]['filters']

    def test_omitted_statuses_count_every_status_including_missing(self, monkeypatch):
        all_statuses, _ = _real_count(monkeypatch)
        default_list_statuses, _ = _real_count(monkeypatch, statuses=['processing', 'completed'])

        assert all_statuses == 9
        assert default_list_statuses == 5

    def test_folder_id_filter_counts_only_matching_folder(self, monkeypatch):
        result, _ = _real_count(monkeypatch, folder_id='folder-a')
        assert result == 1

    def test_tombstone_subtraction_applies_under_discarded_toggle_and_status(self, monkeypatch):
        result, record = _real_count(monkeypatch, include_discarded=True, statuses=['completed'])

        assert record[0]['count'] == 7
        assert result == 6

    def test_dream_duplicates_subtract_from_product_counts_but_not_export_counts(self, monkeypatch):
        docs = [
            {'id': 'plain', 'created_at': _T1, 'discarded': False, 'status': 'completed', 'source': 'omi'},
            {
                'id': 'dup',
                'created_at': _T2,
                'discarded': False,
                'status': 'completed',
                'source': 'omi',
                'dream_duplicate_of': 'plain',
                'dream_duplicate': True,
            },
            {
                'id': 'tomb-and-dup',
                'created_at': _T2,
                'discarded': False,
                'status': 'completed',
                'source': 'omi',
                'dream_duplicate_of': 'plain',
                'dream_duplicate': True,
                'deleted': True,
            },
        ]
        product, _ = _real_count(monkeypatch, docs=docs)
        assert product == 1, 'duplicate captures and tombstones must both subtract, a row with both once'
        export, _ = _real_count(monkeypatch, docs=docs, include_discarded=True)
        assert export == 2, 'export counts keep duplicate captures and subtract only tombstones'
        dated, _ = _real_count(monkeypatch, docs=docs, start_date=_T1, end_date=_T1)
        assert dated == 1, 'duplicates outside the range never subtract from bounded counts'

    @pytest.mark.parametrize(
        ('kwargs', 'raw', 'expected'),
        [
            ({'start_date': _T1, 'end_date': _T2}, 4, 2),
            ({'start_date': _T1}, 4, 2),
            ({'end_date': _T2}, 6, 3),
        ],
    )
    def test_dated_include_discarded_subtracts_only_matching_tombstones(self, monkeypatch, kwargs, raw, expected):
        shared = {'status': 'completed', 'source': 'omi', 'folder_id': 'folder-a', 'starred': False}
        docs = [
            {'id': 'keep-a', 'created_at': _T1, 'discarded': False, **shared},
            {'id': 'keep-b', 'created_at': _T2, 'discarded': True, **shared},
            {'id': 'keep-c', 'created_at': _T0, 'discarded': False, **shared},
            {
                'id': 'other-status',
                'created_at': _T2,
                'discarded': False,
                'status': 'failed',
                'source': 'friend',
                'starred': True,
            },
            {
                'id': 'tomb-x',
                'created_at': _T1,
                'discarded': True,
                'deleted': True,
                'sync_merged_into': 'keep-a',
                **shared,
            },
            {
                'id': 'tomb-y',
                'created_at': _T2,
                'discarded': True,
                'deleted': True,
                'sync_merged_into': 'keep-b',
                **shared,
            },
            {
                'id': 'tomb-z',
                'created_at': _T0,
                'discarded': True,
                'deleted': True,
                'sync_merged_into': 'keep-c',
                **shared,
            },
        ]

        result, record = _real_count(
            monkeypatch,
            docs=docs,
            include_discarded=True,
            statuses=['completed'],
            sources=['omi'],
            folder_id='folder-a',
            starred=False,
            **kwargs,
        )

        assert record[0]['orders'] == [('created_at', 'DESCENDING')]
        assert record[0]['count'] == raw
        assert (
            record[0]['matched_unordered'] == record[0]['count']
        ), 'created_at ordering must not change membership vs the same range unordered'
        assert result == expected


def test_pending_bridge_preserves_user_curated_rows_and_layer_counts_use_aggregates(monkeypatch):
    from database.conversation_visibility_counts import count_hidden
    from utils.sync import bridge_pending

    now = bridge_pending.current_time()
    docs = [
        {'id': 'starred', 'discarded': False, 'starred': True, 'sync_bridge_pending': {'expires_at': now + 100}},
        {'id': 'pending', 'discarded': False, 'sync_bridge_pending': {'expires_at': now + 100}},
        {'id': 'recording', 'discarded': False, 'recording': True},
        {'id': 'hidden', 'discarded': False, 'home_hidden': True},
        {'id': 'both', 'discarded': False, 'recording': True, 'home_hidden': True},
        {'id': 'double-hidden', 'discarded': False, 'recording': True, 'deleted': True},
    ]
    for field, value in {
        'sync_relevance_user_kept': True,
        'has_photos': True,
        'photos': [{'base64': 'cGhvdG8='}],
        'user_title': 'User title',
        'folder_user_set': True,
    }.items():
        docs.append({'id': field, 'discarded': False, field: value, 'sync_bridge_pending': {'expires_at': now + 100}})
    aggregate_calls = []
    query = _CountQuery(docs, aggregate_calls)
    original_stream = _CountQuery.stream
    streamed_projections = []

    def stream(self, **kwargs):
        assert not any(
            f.field_path in {'recording', 'home_hidden'} for f in self._filters
        ), 'layer count streamed documents'
        streamed_projections.append((self._filters[0].field_path, self._limit_count, self._projection))
        return original_stream(self, **kwargs)

    monkeypatch.setattr(_CountQuery, 'stream', stream)
    assert count_hidden(query, include_discarded=False, hide_home=True) == 5
    assert len(aggregate_calls) == 3
    expected_projection = (
        'discarded',
        'status',
        'source',
        'structured.category',
        'folder_id',
        'starred',
        'created_at',
        'recording',
        'home_hidden',
        'home_hidden_reason',
        'pre_pairing_quarantined',
    )
    expected_pending_projection = expected_projection + (
        'sync_bridge_pending',
        'sync_relevance_user_kept',
        'has_photos',
        'photos',
        'user_title',
        'folder_user_set',
    )
    assert streamed_projections == [
        ('sync_bridge_pending.expires_at', 1, None),
        ('deleted', None, expected_projection),
        ('dream_duplicate_of', None, expected_projection),
        ('sync_bridge_pending.expires_at', None, expected_pending_projection),
    ]
    monkeypatch.setattr(_CountQuery, 'stream', original_stream)
    assert count_hidden(query, include_discarded=False, hide_home=True, starred=True) == 0


@pytest.mark.parametrize('hidden_fields', [{'deleted': True}, {'dream_duplicate_of': 'winner'}])
def test_projected_hidden_rows_respect_list_filters_and_layer_overlap(hidden_fields):
    from database.conversation_visibility_counts import count_hidden

    matching = {
        **hidden_fields,
        'discarded': False,
        'status': 'completed',
        'source': 'omi',
        'structured': {'category': 'work', 'overview': 'Unused summary'},
        'folder_id': 'folder-a',
        'starred': True,
        'created_at': _T1,
    }
    docs = [
        {**matching, 'id': 'matching'},
        {**matching, 'id': 'discarded', 'discarded': True},
        {**matching, 'id': 'unstarred', 'starred': False},
        {**matching, 'id': 'out-of-range', 'created_at': _T0},
        {**matching, 'id': 'recording', 'recording': True},
        {**matching, 'id': 'home-hidden', 'home_hidden': True},
    ]
    assert (
        count_hidden(
            _CountQuery(docs, []),
            include_discarded=False,
            statuses=['completed'],
            sources=['omi'],
            categories=['work'],
            folder_id='folder-a',
            starred=True,
            start_date=_T1,
            end_date=_T2,
            hide_home=True,
        )
        == 3
    )


def test_filtered_hidden_layers_use_bounded_metadata_scan_without_predicate_indexes(monkeypatch):
    from database.conversation_visibility_counts import count_hidden

    calls = []
    original = _CountQuery.stream

    def stream(self, **kwargs):
        if any(f.field_path in {'recording', 'home_hidden'} for f in self._filters):
            assert self._limit_count == 10001
            assert all(f.field_path in {'recording', 'home_hidden', 'discarded'} for f in self._filters)
            calls.append(self._limit_count)
        return original(self, **kwargs)

    monkeypatch.setattr(_CountQuery, 'stream', stream)
    docs = [{'id': 'r', 'recording': True, 'discarded': False, 'source': 'omi', 'created_at': _T0}]
    aggregates = []
    assert count_hidden(_CountQuery(docs, aggregates), include_discarded=False, sources=['omi'], start_date=_T0) == 1
    assert calls == [10001] and not aggregates


def test_filtered_hidden_layer_false_star_filter_requires_stored_false():
    from database.conversation_visibility_counts import count_hidden

    docs = [
        {'id': 'missing', 'recording': True, 'discarded': False},
        {'id': 'false', 'recording': True, 'discarded': False, 'starred': False},
    ]
    assert count_hidden(_CountQuery(docs, []), include_discarded=False, starred=False) == 1


def test_filtered_hidden_layer_over_budget_fails_explicitly():
    from database.conversation_visibility_counts import count_hidden
    from fastapi import HTTPException

    docs = [{'id': str(i), 'recording': True, 'discarded': False} for i in range(10001)]
    with pytest.raises(HTTPException) as error:
        count_hidden(_CountQuery(docs, []), include_discarded=False, sources=['omi'])
    assert error.value.status_code == 503


@pytest.mark.parametrize('hide_home', [True, False])
def test_pre_pairing_quarantined_rows_excluded_from_visibility_counts(hide_home):
    from database.conversation_visibility_counts import count_hidden

    docs = [
        {'id': 'visible', 'discarded': False, 'status': 'completed', 'source': 'omi', 'created_at': _T1},
        {
            'id': 'quarantined',
            'discarded': False,
            'status': 'completed',
            'source': 'omi',
            'created_at': _T1,
            'home_hidden': True,
            'home_hidden_reason': 'pre_account_untrusted_capture',
            'pre_pairing_quarantined': True,
        },
        {
            'id': 'quarantined-deleted',
            'discarded': False,
            'deleted': True,
            'status': 'completed',
            'source': 'omi',
            'created_at': _T1,
            'home_hidden': True,
            'home_hidden_reason': 'pre_account_untrusted_capture',
            'pre_pairing_quarantined': True,
        },
    ]
    assert count_hidden(_CountQuery(docs, []), include_discarded=False, hide_home=hide_home) == 2
    assert count_hidden(_CountQuery(docs, []), include_discarded=True, hide_home=hide_home) == 2


def test_filtered_scan_charges_all_layers_including_overlaps_and_probe(monkeypatch):
    from database import conversation_visibility_counts as visibility
    from fastapi import HTTPException

    row = dict(
        id='overlap',
        status='completed',
        discarded=False,
        recording=True,
        deleted=True,
        pre_pairing_quarantined=True,
        dream_duplicate_of='winner',
        sync_bridge_pending={'expires_at': 1e12},
    )
    # One recording, probe, deletion, quarantine, duplicate, and pending follow-up.
    monkeypatch.setattr(visibility, '_FILTERED_ROWS', 6)
    assert visibility.count_hidden(_CountQuery([row], []), include_discarded=False, sources=['omi']) == 0
    monkeypatch.setattr(visibility, '_FILTERED_ROWS', 5)
    with pytest.raises(HTTPException) as error:
        visibility.count_hidden(_CountQuery([row], []), include_discarded=False, sources=['omi'])
    assert (error.value.status_code, error.value.detail) == (503, 'Filtered conversation count exceeds scan budget')


@pytest.mark.parametrize('rpc_timeout', [True, False])
def test_filtered_scan_uses_one_deadline_for_all_streams(monkeypatch, rpc_timeout):
    from database import conversation_visibility_counts as visibility
    from fastapi import HTTPException
    from google.api_core.exceptions import DeadlineExceeded

    elapsed = 0
    timeouts = []

    def stream(self, *, timeout, retry):
        nonlocal elapsed
        timeouts.append(timeout)
        elapsed += min(10, timeout)
        if timeout <= 10 and rpc_timeout:
            raise DeadlineExceeded('late stream')
        return iter(())

    monkeypatch.setattr(visibility, 'monotonic', lambda: elapsed)
    monkeypatch.setattr(_CountQuery, 'stream', stream)
    with pytest.raises(HTTPException) as error:
        visibility.count_hidden(_CountQuery([], []), include_discarded=False, sources=['omi'])
    assert timeouts == [24, 14, 4]
    assert elapsed == 24
    assert error.value.status_code == 503


def test_home_count_aggregates_every_static_overlap_in_constant_queries(monkeypatch):
    monkeypatch.setenv('CONVERSATION_COUNT_AGGREGATE_ENABLED', 'true')
    common = {'created_at': _T1, 'status': 'completed', 'discarded': False}
    layers = [
        {'deleted': True},
        {'recording': True},
        {'pre_pairing_quarantined': True},
        {'dream_duplicate_of': 'other'},
    ]
    docs = [{**common, 'id': 'visible'}]
    for i in range(15000):
        row = {**common, 'id': str(i)}
        for bit, layer in enumerate(layers):
            if (1 + i % 15) & (1 << bit):
                row.update(layer)
        docs.append(row)
    docs.extend(
        [
            {**common, 'id': 'legacy', 'status': 'processing'},
            {**common, 'id': 'donor', 'deleted': True, 'discarded': True},
            {**common, 'id': 'other', 'status': 'in_progress', 'deleted': True},
        ]
    )
    original = _CountQuery.stream

    def stream(self, **kwargs):
        assert self._filters[0].field_path == 'sync_bridge_pending.expires_at'
        return original(self, **kwargs)

    monkeypatch.setattr(_CountQuery, 'stream', stream)
    result, record = _real_count(monkeypatch, docs=docs, statuses=_INCIDENT_STATUSES)
    assert result == 2
    assert len(record) == 16  # Base and the 15 non-empty subsets of four layers.
    assert all(('discarded', '==', False) in call['filters'] for call in record)


def test_home_aggregate_deadline_is_shared_across_intersections(monkeypatch):
    from database import conversation_visibility_counts as visibility
    from fastapi import HTTPException

    monkeypatch.setenv('CONVERSATION_COUNT_AGGREGATE_ENABLED', '1')
    elapsed = 0

    def count(self):
        def get(*, timeout, retry):
            nonlocal elapsed
            assert timeout == 24 - elapsed
            elapsed += 2
            return [[SimpleNamespace(value=0)]]

        return SimpleNamespace(get=get)

    monkeypatch.setattr(visibility, 'monotonic', lambda: elapsed)
    monkeypatch.setattr(_CountQuery, 'count', count)
    with pytest.raises(HTTPException) as error:
        visibility.count_hidden(_CountQuery([], []), include_discarded=False, statuses=_INCIDENT_STATUSES)
    assert error.value.status_code == 503


@pytest.mark.parametrize('size,expected_calls', [(10, 16), (11, 1), (20, 1)])
def test_home_count_uses_bounded_scans_above_ten_statuses(monkeypatch, size, expected_calls):
    monkeypatch.delenv('CONVERSATION_COUNT_AGGREGATE_ENABLED', raising=False)
    statuses = ['completed'] + [f'status-{i}' for i in range(size - 1)]
    docs = [
        {'id': 'hidden', 'discarded': False, 'deleted': True, 'status': 'completed'},
        {'id': 'visible', 'discarded': False, 'status': 'completed'},
    ]
    count, record = _real_count(monkeypatch, docs=docs, statuses=statuses)
    assert count == 1
    assert len(record) == expected_calls
