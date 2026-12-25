"""The recordings a pass did not load, asked for before a card borrows sound."""

from datetime import timedelta
from types import SimpleNamespace

from database import conversations_v3 as store, conversations_v3_nearby
from tests.unit.test_conversations_v3_review import AT


class Query:
    def __init__(self, rows):
        self.rows, self.asked = rows, []

    def _step(self, *args, **kwargs):
        self.asked.append((args, kwargs))
        return self

    collection = document = order_by = select = _step

    def where(self, *, filter):
        self.asked.append((filter.field_path, filter.op_string, filter.value))
        return self

    def limit(self, count):
        return SimpleNamespace(
            stream=lambda **_how: [SimpleNamespace(id=rid, to_dict=lambda row=row: row) for rid, row in self.rows][
                :count
            ]
        )


def test_only_recordings_that_can_reach_the_moment_and_were_not_loaded():
    query = Query([('loaded', {'claims': []}), ('unread', {'deleted_spans': []})])
    found = conversations_v3_nearby.nearby('u', AT, AT + timedelta(minutes=1), {'loaded'}, firestore_client=query)
    assert found == [{'id': 'unread', 'deleted_spans': []}]
    bounds = [step for step in query.asked if step[0] in ('recording', 'started_at')]
    assert bounds == [
        ('recording', '==', True),
        ('started_at', '>=', AT - conversations_v3_nearby.LONGEST),
        ('started_at', '<', AT + timedelta(minutes=1)),
    ]


def test_a_page_that_may_be_cut_says_so():
    rows = [(str(n), {}) for n in range(conversations_v3_nearby.LIMIT + 1)]
    assert conversations_v3_nearby.nearby('u', AT, AT, set(), firestore_client=Query(rows)) is None
    assert len(conversations_v3_nearby.nearby('u', AT, AT, set(), firestore_client=Query(rows[1:]))) == len(rows) - 1


def test_one_recording_in_full_or_nothing(monkeypatch):
    row = {'recording': True, 'started_at': AT, 'finished_at': AT, 'transcript_segments': []}
    rows = {
        'live': row,
        'card': {**row, 'recording': False, 'v3_derived': True},
        'private': {**row, 'data_protection_level': 'private'},
    }

    def document(rid):
        held = SimpleNamespace(id=rid, exists=rid in rows, update_time=AT, to_dict=lambda: dict(rows[rid]))
        return SimpleNamespace(get=lambda **_how: held)

    monkeypatch.setattr(store, 'user_conversations', lambda _client, _uid: SimpleNamespace(document=document))
    found = conversations_v3_nearby.recording('u', 'live', firestore_client=object())
    assert found is not None and found['id'] == 'live' and {'_v3_fence', '_v3_revision'} <= found.keys()
    for rid in ('card', 'private', 'missing'):
        assert conversations_v3_nearby.recording('u', rid, firestore_client=object()) is None
