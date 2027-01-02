"""Wrapped generation: end-to-end orchestration, local-year bounds, duration, and action-item window counts."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import FailedPrecondition

import database.action_items as action_items_db
import database.wrapped as wrapped_db
import utils.wrapped.generate_2025 as wrapped
from database.wrapped import WrappedStatus
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

UID = 'u1'
DOC = ('users', UID, 'wrapped', '2025')
FAILED = 'Failed to generate Wrapped. Please try again later.'
SECTIONS = {
    '_determine_archetype_with_llm': {'name': 'Builder', 'description': 'd'},
    '_find_top_phrases_with_llm': [{'phrase': 'p', 'context': 'c'}],
    '_analyze_memorable_days_with_llm': {'most_fun_day': {'title': 't'}},
    '_find_funniest_event_with_llm': {'title': 't'},
    '_find_most_embarrassing_event_with_llm': {'title': 't'},
    '_find_top_buddies_with_llm': [{'name': 'Sam'}],
    '_find_obsessions_with_llm': {'show': 's'},
    '_find_movie_recommendations_with_llm': ['m'],
    '_find_struggles_and_wins_with_llm': {'struggle': {'title': 't'}, 'personal_win': {'title': 'w'}},
}


@pytest.fixture
def store(monkeypatch):
    client = StrictFirestore({})
    monkeypatch.setattr(wrapped_db, 'db', client)
    return client


def _row(status, *, minutes_old=0, generation_id='old'):
    return {
        'year': 2025,
        'status': status,
        'generation_id': generation_id,
        'updated_at': datetime.now(timezone.utc) - timedelta(minutes=minutes_old),
    }


def _conv(created_at, title='Talk', segments=(), **fields):
    return SimpleNamespace(
        is_locked=False,
        created_at=created_at,
        structured=SimpleNamespace(title=title, overview='overview', category=None),
        transcript_segments=list(segments),
        **fields,
    )


@pytest.fixture
def run(store, monkeypatch):
    """The whole generation with fake reads and sections; each part can be replaced before calling it."""
    store.rows[DOC] = _row(WrappedStatus.PROCESSING, generation_id='mine')
    env = SimpleNamespace(
        conversations=[], tasks=[], zone=None, notify=MagicMock(), reads=[], generation_id='mine', store=store
    )

    def conversations(**kwargs):
        env.reads.append((kwargs['start_date'], kwargs['end_date']))
        return env.conversations

    def tasks(**kwargs):
        env.reads.append((kwargs['start_date'], kwargs['end_date']))
        return env.tasks

    patches = [
        (wrapped, 'generated_compute_allowed', lambda *_a, **_k: True),
        (wrapped.notification_db, 'get_user_time_zone', lambda _uid: env.zone),
        (wrapped.conversations_db, 'get_conversations_without_photos', conversations),
        (wrapped.action_items_db, 'get_action_items', tasks),
        (wrapped.generation_disclosure, 'context', lambda _uid, rows, **_k: rows),
        (wrapped.generation_disclosure, 'sourced', lambda _uid, rows, **_k: rows),
        (wrapped, 'deserialize_conversations', lambda rows: rows),
        (wrapped, '_send_wrapped_ready_notification', env.notify),
        *((wrapped, name, lambda *_a, _value=value, **_k: _value) for name, value in SECTIONS.items()),
    ]
    for target, attr, value in patches:
        monkeypatch.setattr(target, attr, value)

    def generate():
        wrapped.generate_wrapped_2025(UID, 2025, generation_id=env.generation_id)
        return store.rows[DOC]

    env.generate = generate
    return env


class TestGeneration:
    def test_complete_run_is_saved_and_announced(self, run):
        row = run.generate()
        assert row['status'] == WrappedStatus.DONE
        assert row['result']['top_buddies'] == [{'name': 'Sam'}]
        assert row['result']['context_coverage'] == 'complete'
        run.notify.assert_called_once_with(UID)

    def test_refused_compute_ends_in_error(self, run, monkeypatch):
        monkeypatch.setattr(wrapped, 'generated_compute_allowed', lambda *_a, **_k: False)
        row = run.generate()
        assert (row['status'], row['error']) == (
            WrappedStatus.ERROR,
            'Wrapped generation is currently unavailable.',
        )
        assert run.reads == []

    @pytest.mark.parametrize('section', SECTIONS)
    def test_any_missing_section_fails_the_run(self, run, monkeypatch, section):
        monkeypatch.setattr(wrapped, section, lambda *_a, **_k: None)
        row = run.generate()
        assert (row['status'], row['error'], row['result']) == (WrappedStatus.ERROR, FAILED, None)
        run.notify.assert_not_called()

    def test_superseded_run_neither_saves_nor_announces(self, run):
        run.generation_id = 'superseded'
        row = run.generate()
        assert row['status'] == WrappedStatus.PROCESSING and 'result' not in row
        run.notify.assert_not_called()

    @pytest.mark.parametrize(
        'zone,start',
        [
            ('America/Los_Angeles', datetime(2025, 1, 1, 8, tzinfo=timezone.utc)),
            ('Asia/Tokyo', datetime(2024, 12, 31, 15, tzinfo=timezone.utc)),
            (None, datetime(2025, 1, 1, tzinfo=timezone.utc)),
            ('Not/AZone', datetime(2025, 1, 1, tzinfo=timezone.utc)),
        ],
    )
    def test_reads_the_local_year(self, run, zone, start):
        run.zone = zone
        run.generate()
        assert run.reads == [(start, start + timedelta(days=365))] * 2

    def test_days_active_are_local_days(self, run):
        # One Los Angeles evening that crosses midnight UTC.
        run.conversations = [
            _conv(datetime(2025, 6, 2, 1, tzinfo=timezone.utc)),
            _conv(datetime(2025, 6, 1, 23, tzinfo=timezone.utc)),
        ]
        run.zone = 'America/Los_Angeles'
        assert run.generate()['result']['days_active'] == 1

    def test_unknown_duration_adds_no_time(self, run):
        when = datetime(2025, 6, 1, tzinfo=timezone.utc)
        run.conversations = [
            _conv(when, segments=[SimpleNamespace(text='hi', start=0, end=7200, is_user=True)]),
            _conv(when),
        ]
        assert run.generate()['result']['total_time_hours'] == 2.0

    def test_sampled_context_is_recorded(self, run, monkeypatch):
        monkeypatch.setattr(wrapped, 'DECISION_STYLE_CONTEXT_CHARS', 200)
        when = datetime(2025, 6, 1, tzinfo=timezone.utc)
        run.conversations = [_conv(when) for _ in range(20)]
        assert run.generate()['result']['context_coverage'] == 'sampled'


class TestTaskCounts:
    @pytest.fixture
    def capped(self, run):
        run.tasks = [{'id': str(i), 'completed': i < 500, 'is_locked': i == 1999} for i in range(2000)]
        return run

    def _tasks(self, row):
        return row['result']['total_action_items'], row['result']['completed_action_items']

    def test_short_list_is_not_counted_again(self, run, monkeypatch):
        count = MagicMock()
        monkeypatch.setattr(wrapped.action_items_db, 'count_action_items_for_window', count)
        run.tasks = [{'completed': True}, {'completed': False}, {'completed': True, 'is_locked': True}]
        assert self._tasks(run.generate()) == (2, 1)
        count.assert_not_called()

    def test_capped_list_uses_the_counts_less_undisclosed_rows(self, capped, monkeypatch):
        monkeypatch.setattr(wrapped.action_items_db, 'count_action_items_for_window', lambda *_: (5000, 3000))
        monkeypatch.setattr(wrapped.generation_disclosure, 'sourced', lambda _uid, rows, **_k: rows[10:])
        assert self._tasks(capped.generate()) == (4990, 2990)

    def test_capped_list_without_an_index_keeps_the_list_count(self, capped, monkeypatch):
        monkeypatch.setattr(wrapped.action_items_db, 'count_action_items_for_window', lambda *_: None)
        assert self._tasks(capped.generate()) == (1999, 500)

    def test_window_count_takes_off_deleted_and_locked_rows(self, monkeypatch):
        start, end = datetime(2025, 1, 1, tzinfo=timezone.utc), datetime(2026, 1, 1, tzinfo=timezone.utc)
        inside, outside = datetime(2025, 5, 1, tzinfo=timezone.utc), datetime(2024, 5, 1, tzinfo=timezone.utc)
        flagged = {
            'deleted': {
                'a': {'created_at': inside, 'completed': True},
                'b': {'created_at': inside},
                'c': {'created_at': outside, 'completed': True},
            },
            'is_locked': {'a': {'created_at': inside, 'completed': True}, 'd': {'created_at': inside}},
        }

        class Query:
            def __init__(self, fields=()):
                self.fields = fields

            def where(self, *, filter):
                return Query((*self.fields, filter.field_path))

            def order_by(self, *_a, **_k):
                return self

            select = limit = order_by

            def count(self):
                value = 2500 if 'completed' in self.fields else 4000
                return SimpleNamespace(get=lambda: [[SimpleNamespace(value=value)]])

            def stream(self, **_k):
                rows = flagged[self.fields[0]]
                return iter([SimpleNamespace(id=key, to_dict=lambda row=row: row) for key, row in rows.items()])

        client = MagicMock()
        client.collection.return_value.document.return_value.collection.return_value = Query()
        monkeypatch.setattr(action_items_db, 'db', client)
        assert action_items_db.count_action_items_for_window(UID, start, end) == (3997, 2499)

        monkeypatch.setattr(action_items_db, '_count_query', MagicMock(side_effect=FailedPrecondition('no index')))
        assert action_items_db.count_action_items_for_window(UID, start, end) is None
