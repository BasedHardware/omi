"""The silence pushes' Firestore reads of capture without a conversation and of their outcomes,
run against an in-memory client: ``capture_since`` and ``iter_conversations_seen``."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import pytest

import database.notifications as notification_db

NOW = datetime(2026, 12, 2, 18, 5, tzinfo=timezone.utc)
DAY_AGO = NOW - timedelta(hours=24)
UID = 'u1'
LEDGER = 'sync_content_ledger'


class _Doc:
    def __init__(self, doc_id: str, fields: Optional[Dict[str, Any]]) -> None:
        self.id = doc_id
        self.exists = fields is not None
        self._fields = fields

    def to_dict(self) -> Optional[Dict[str, Any]]:
        return dict(self._fields) if self._fields is not None else None


class _Query:
    def __init__(self, store: '_Store', path: str, steps: Tuple[Any, ...] = ()) -> None:
        self.store, self.path, self.steps = store, path, steps

    def _then(self, *step: Any) -> '_Query':
        return _Query(self.store, self.path, self.steps + (step,))

    def where(self, *, filter: Any) -> '_Query':
        return self._then('where', filter.field_path, filter.op_string, filter.value)

    def order_by(self, field: str, direction: str = 'ASCENDING') -> '_Query':
        return self._then('order_by', field, direction)

    def limit(self, count: int) -> '_Query':
        return self._then('limit', count)

    def select(self, fields: List[str]) -> '_Query':
        return self._then('select', tuple(fields))

    def stream(self) -> List[_Doc]:
        self.store.queries.append((self.path, self.steps))
        rows = list(self.store.docs.get(self.path, {}).items())
        compare = {
            '>=': lambda a, b: a >= b,
            '<': lambda a, b: a < b,
            '==': lambda a, b: a == b,
        }
        for step in self.steps:
            if step[0] == 'where':
                _kind, field, op, value = step
                rows = [(i, f) for i, f in rows if field in f and compare[op](f[field], value)]
            elif step[0] == 'order_by':
                rows.sort(key=lambda item: item[1][step[1]], reverse=step[2] == 'DESCENDING')
            elif step[0] == 'limit':
                rows = rows[: step[1]]
        return [_Doc(doc_id, fields) for doc_id, fields in rows]


class _Ref(_Query):
    def document(self, doc_id: str) -> '_Ref':
        return _Ref(self.store, f'{self.path}/{doc_id}')

    def collection(self, name: str) -> '_Ref':
        return _Ref(self.store, f'{self.path}/{name}')


class _Store:
    """``docs[collection path][doc id] = fields``."""

    def __init__(self) -> None:
        self.docs: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.queries: List[Tuple[str, Tuple[Any, ...]]] = []
        self.gets: List[str] = []

    def add(self, collection: str, doc_id: str, **fields: Any) -> None:
        self.docs.setdefault(f'users/{UID}/{collection}', {})[doc_id] = fields

    def collection(self, name: str) -> _Ref:
        return _Ref(self, name)

    def get_all(self, refs: List[_Ref], field_paths: Optional[List[str]] = None) -> List[_Doc]:
        found = []
        for ref in refs:
            collection, _, doc_id = ref.path.rpartition('/')
            self.gets.append(ref.path)
            found.append(_Doc(doc_id, self.docs.get(collection, {}).get(doc_id)))
        return found


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    monkeypatch.setattr('utils.sync.stage.current_stage', lambda: 'prod')
    return _Store()


def _capture(store: _Store, silent_hours: float = 30) -> Optional[str]:
    return notification_db.capture_since(UID, NOW - timedelta(hours=silent_hours), DAY_AGO, NOW, firestore_client=store)


def _upload(store: _Store, doc_id: str, hours_ago: float, status: str, made: bool = False) -> None:
    result = {'new_memories': ['c1'] if made else [], 'updated_memories': []}
    store.add(LEDGER, doc_id, created_at=NOW - timedelta(hours=hours_ago), status=status, result=result)


# ------------------------------------------------------------------ uploads


def test_nothing_on_record_is_no_capture(store: _Store):
    assert _capture(store) is None


def test_the_upload_that_carried_the_last_conversation_is_no_capture(store: _Store):
    """The review's probe (a): audio ended 26 hours ago, its upload completed 12 hours ago."""
    _upload(store, 'up', 12, 'completed', made=True)
    assert _capture(store, silent_hours=26) is None


def test_an_upload_that_extended_a_conversation_is_no_capture(store: _Store):
    store.add(
        LEDGER,
        'up',
        created_at=NOW - timedelta(hours=12),
        status='completed',
        result={'new_memories': [], 'updated_memories': ['c1']},
    )
    assert _capture(store) is None


@pytest.mark.parametrize('status', ['completed', 'processing', 'retryable', 'held', 'partial', 'owner_cancelled'])
def test_an_upload_of_the_last_day_that_made_no_conversation_is_capture(store: _Store, status: str):
    _upload(store, 'conversation', 13, 'completed', made=True)
    _upload(store, 'silence', 12, status)
    assert _capture(store) == 'upload_arrived'


def test_many_old_completed_uploads_are_no_capture(store: _Store):
    """The review's probe (b): 25 completed uploads 58 hours ago, within a 60-hour silence."""
    for n in range(25):
        _upload(store, f'up{n}', 58, 'completed')
    assert _capture(store, silent_hours=60) is None


@pytest.mark.parametrize(
    'status, record',
    [
        ('processing', 'upload_unfinished'),
        ('held', 'upload_unfinished'),
        ('partial', 'upload_unfinished'),
        # The review's probe (c): none of these is waiting on anything.
        ('owner_cancelled', None),
        ('retryable', None),
        ('completed', None),
    ],
)
def test_only_an_upload_still_on_its_way_since_the_silence_began_is_unfinished(
    store: _Store, status: str, record: Optional[str]
):
    _upload(store, 'up', 40, status)
    assert _capture(store, silent_hours=50) == record


def test_an_unfinished_upload_from_before_the_silence_is_no_capture(store: _Store):
    _upload(store, 'up', 40, 'processing')
    assert _capture(store, silent_hours=30) is None


def test_a_full_read_of_finished_uploads_is_no_capture(store: _Store):
    for n in range(notification_db.CAPTURE_LEDGER_ROWS):
        _upload(store, f'new{n}', 30 + n / 100, 'completed')
    _upload(store, 'old', 45, 'processing')  # past the rows read, newest first
    assert _capture(store, silent_hours=50) is None


def test_the_ledger_reads_are_bounded_and_field_masked(store: _Store):
    _capture(store, silent_hours=50)
    arrivals, earlier = [steps for path, steps in store.queries if path.endswith(LEDGER)]
    assert ('where', 'created_at', '>=', DAY_AGO) in arrivals and ('where', 'created_at', '<', NOW) in arrivals
    assert ('limit', notification_db.CAPTURE_LEDGER_ROWS) in arrivals
    assert ('select', ('created_at', 'status', 'result.new_memories', 'result.updated_memories')) in arrivals
    assert ('where', 'created_at', '<', DAY_AGO) in earlier and ('select', ('status',)) in earlier


def test_a_silence_shorter_than_a_day_reads_no_earlier_uploads(store: _Store):
    _capture(store, silent_hours=20)
    assert len([path for path, _steps in store.queries if path.endswith(LEDGER)]) == 1


# ------------------------------------------------------------------ capture sockets


def _session(store: _Store, doc_id: str, conversation_id: str, active_hours_ago: float, created_hours_ago: float):
    store.add(
        'recording_sessions',
        doc_id,
        conversation_id=conversation_id,
        created_at=NOW - timedelta(hours=created_hours_ago),
        lease_expires_at=NOW - timedelta(hours=active_hours_ago) + notification_db.CAPTURE_SESSION_LEASE,
    )


def test_a_socket_whose_conversation_was_kept_is_no_capture(store: _Store):
    """A desktop or phone-mic socket keeps its conversation row; the silence check reads that row itself."""
    _session(store, 's1', 'c1', 2, 2)
    store.add('conversations', 'c1', created_at=NOW - timedelta(hours=2), source='desktop')
    assert _capture(store) is None
    assert store.gets == [f'users/{UID}/conversations/c1']


def test_a_socket_whose_conversation_was_not_kept_is_capture(store: _Store):
    _session(store, 's1', 'gone', 2, 2)
    assert _capture(store) == 'listen_session'


def test_a_few_sockets_are_read_not_only_the_newest(store: _Store):
    for n in range(notification_db.CAPTURE_SESSION_ROWS - 1):
        _session(store, f'kept{n}', f'c{n}', 1 + n / 10, 1 + n / 10)
        store.add('conversations', f'c{n}', created_at=NOW - timedelta(hours=1))
    _session(store, 'parked', 'gone', 5, 5)
    assert _capture(store) == 'listen_session'


def test_a_resumed_socket_is_read_by_its_last_audio(store: _Store):
    """Created three days ago, resumed with audio two hours ago: no new session document."""
    _session(store, 's1', 'gone', 2, 72)
    assert _capture(store) == 'listen_session'


def test_a_socket_whose_last_audio_was_over_a_day_ago_is_no_capture(store: _Store):
    _session(store, 's1', 'gone', 25, 26)
    assert _capture(store) is None


def test_the_socket_read_is_bounded(store: _Store):
    _capture(store)
    ((_path, steps),) = [(path, steps) for path, steps in store.queries if path.endswith('recording_sessions')]
    assert ('where', 'lease_expires_at', '>=', DAY_AGO + notification_db.CAPTURE_SESSION_LEASE) in steps
    assert ('limit', notification_db.CAPTURE_SESSION_ROWS) in steps
    assert ('select', ('conversation_id',)) in steps


def test_the_capture_read_pins_the_ledger_and_session_constants():
    from database.recording_sessions import RECORDING_SESSION_LEASE_DURATION
    from database.sync_ledger import BATCH_PARTIAL_STATUS

    assert notification_db.CAPTURE_SESSION_LEASE == RECORDING_SESSION_LEASE_DURATION
    assert BATCH_PARTIAL_STATUS in notification_db.UNFINISHED_UPLOAD_STATUSES


# ------------------------------------------------------------------ the outcomes' read


def test_the_outcome_read_says_which_rows_the_app_shows(store: _Store):
    store.add('conversations', 'before', created_at=NOW - timedelta(minutes=1), source='omi')
    store.add('conversations', 'recording', created_at=NOW + timedelta(hours=1), source='omi', recording=True)
    store.add('conversations', 'shown', created_at=NOW + timedelta(hours=2), source='omi', status='completed')
    store.add('conversations', 'discarded', created_at=NOW + timedelta(hours=3), source='omi', discarded=True)
    store.add('conversations', 'after', created_at=NOW + timedelta(hours=24), source='omi')
    rows = list(
        notification_db.iter_conversations_seen(UID, NOW, NOW + timedelta(hours=24), 10, firestore_client=store)
    )
    assert [(row.created_at - NOW, row.source, row.visible) for row in rows] == [
        (timedelta(hours=1), 'omi', False),
        (timedelta(hours=2), 'omi', True),
        (timedelta(hours=3), 'omi', False),
    ]
    rows = list(notification_db.iter_conversations_seen(UID, NOW, NOW + timedelta(hours=24), 2, firestore_client=store))
    assert len(rows) == 2
