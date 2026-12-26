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
