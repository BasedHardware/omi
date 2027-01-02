"""Regenerating a daily summary replaces the stored one in place.

The generator allocates a new UUID each time, so update_daily_summary must pin the stored payload's id back
to the existing document id: readers key off summary['id'].
"""

import database.daily_summaries as daily_summaries
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

PATH = ('users', 'uid-abc', daily_summaries.DAILY_SUMMARIES_COLLECTION, 'existing-summary-id')


def _update(monkeypatch, summary):
    store = StrictFirestore({PATH: {'id': 'existing-summary-id', 'headline': 'Old', 'only_in_old': True}})
    monkeypatch.setattr(daily_summaries, 'db', store)
    daily_summaries.update_daily_summary('uid-abc', 'existing-summary-id', summary)
    return store.rows[PATH]


def test_update_daily_summary_forces_id_to_existing_doc_id(monkeypatch):
    stored = _update(monkeypatch, {'id': 'freshly-generated-uuid', 'date': '2026-06-02', 'headline': 'Updated'})
    assert stored == {'id': 'existing-summary-id', 'date': '2026-06-02', 'headline': 'Updated'}


def test_update_daily_summary_preserves_other_fields(monkeypatch):
    fields = {
        'date': '2026-06-02',
        'headline': 'H',
        'overview': 'O',
        'day_emoji': '🎉',
        'stats': {'total_conversations': 7},
        'regenerated_at': '2026-06-02T12:00:00',
        'visibility': 'shared',
    }
    assert _update(monkeypatch, {'id': 'x', **fields}) == {'id': 'existing-summary-id', **fields}


def test_date_anchor_serializes_creation_and_allows_replacement_after_deletion():
    marker = ('users', 'uid-abc', 'daily_summary_generation', '2026-06-02')
    store = StrictFirestore({marker: {'status': 'pending'}})

    def create(data):
        return daily_summaries.create_daily_summary_if_absent('uid-abc', data, firestore_client=store)

    first = {'id': 'first', 'date': marker[-1]}
    second = {**first, 'id': 'second'}
    assert create(first) == ('first', True, first)
    assert store.rows[marker]['summary_id'] == 'first'
    assert store.rows[marker]['status'] == 'pending'
    assert create(second) == ('first', False, first)
    assert PATH[:-1] + ('second',) not in store.rows
    other = {'id': 'other', 'date': '2026-06-03'}
    assert create(other) == ('other', True, other)
    del store.rows[PATH[:-1] + ('first',)]
    assert create(second) == ('second', True, second)
    assert store.rows[marker]['summary_id'] == 'second'


def test_unanchored_visible_recap_wins_but_hidden_recap_does_not():
    legacy = {'date': '2026-06-02'}
    store = StrictFirestore({PATH: legacy})
    candidate = {'id': 'new', **legacy}
    create = daily_summaries.create_daily_summary_if_absent
    assert create('uid-abc', candidate, firestore_client=store) == (PATH[-1], False, legacy)
    assert store.rows == {PATH: legacy}
    store.rows[PATH]['hidden'] = True
    assert create('uid-abc', candidate, firestore_client=store) == ('new', True, candidate)


def test_suppressed_source_recap_is_not_reused_and_is_replaced(monkeypatch):
    marker = ('users', 'uid-abc', 'daily_summary_generation', '2026-06-02')
    stale = {'id': 'stale-id', 'date': '2026-06-02', 'conversation_refs': [{'id': 'deleted-conv'}]}
    store = StrictFirestore({marker: {'summary_id': 'stale-id'}, PATH[:-1] + ('stale-id',): stale})
    monkeypatch.setattr(
        daily_summaries,
        'visible_records',
        lambda uid, rows, **kwargs: [r for r in rows if r.get('id') != 'stale-id'],
    )
    fresh = {'id': 'fresh-id', 'date': '2026-06-02', 'conversation_refs': [{'id': 'live-conv'}]}
    assert daily_summaries.create_daily_summary_if_absent('uid-abc', fresh, firestore_client=store) == (
        'fresh-id',
        True,
        fresh,
    )
    assert store.rows[marker]['summary_id'] == 'fresh-id'
    assert store.rows[PATH[:-1] + ('fresh-id',)] == fresh


def test_ambiguous_commit_retry_preserves_created_true():
    marker = ('users', 'uid-abc', 'daily_summary_generation', '2026-06-02')
    candidate = {'id': 'same-uuid', 'date': '2026-06-02', 'headline': 'Committed'}
    store = StrictFirestore({marker: {'summary_id': 'same-uuid'}, PATH[:-1] + ('same-uuid',): candidate})
    assert daily_summaries.create_daily_summary_if_absent('uid-abc', candidate, firestore_client=store) == (
        'same-uuid',
        True,
        candidate,
    )
