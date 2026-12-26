"""The counting script reads within its limit, resumes, and reports totals only."""

import json
import stat
from types import SimpleNamespace

import pytest

from scripts import count_restricted_memory_text as script

ROWS = [
    ({'content': 'Likes tea', 'sensitivity_labels': []}, None),
    ({'content': 'Allergic to penicillin', 'sensitivity_labels': ['secret']}, 'ordinary_text'),
    ({'content': 'My password is sunflower', 'sensitivity_labels': ['secret']}, 'secret_word'),
    ({'content': 'Uses a hardware key', 'sensitivity_labels': ['credential']}, 'never_listed_label'),
    ({'content': 'Has a note', 'sensitivity_labels': ['health'], 'promotion': {'tags': ['pin']}}, 'secret_word'),
]


class Database:
    """Supports only the reads the script makes, so any write raises AttributeError."""

    def __init__(self):
        self.reads = 0

    def collection_group(self, name):
        assert name == 'memory_items'
        return Query(self)

    def document(self, path):
        return SimpleNamespace(path=path)


class Query:
    def __init__(self, db, limit=0, after=''):
        self.db, self.maximum, self.after = db, limit, after

    def select(self, _fields):
        return self

    def order_by(self, field):
        assert field == '__name__'
        return self

    def limit(self, maximum):
        return Query(self.db, maximum, self.after)

    def start_after(self, cursor):
        return Query(self.db, self.maximum, cursor['__name__'].path)

    def stream(self):
        for index, (row, _) in enumerate(ROWS):
            path = f'users/synthetic-owner/memory_items/{index}'
            if path > self.after and self.maximum:
                self.maximum -= 1
                self.db.reads += 1
                yield SimpleNamespace(reference=SimpleNamespace(path=path), to_dict=lambda row=row: dict(row))


@pytest.mark.parametrize('row, reason', ROWS)
def test_each_row_counts_once(row, reason):
    assert script.reason_for(row) == reason


def test_the_limit_holds_and_the_next_run_continues(tmp_path):
    db, state_file = Database(), tmp_path / 'state.json'
    first = script.count(db, max_reads=2, state_file=state_file)
    assert (first['reads_this_run'], first['done'], first['totals']) == (2, False, {'ordinary_text': 1})
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
    second = script.count(db, max_reads=100, state_file=state_file)
    assert second['reads_this_run'] == 3 and second['done']
    assert second['totals'] == {'never_listed_label': 1, 'ordinary_text': 1, 'secret_word': 2}
    assert script.count(db, max_reads=100, state_file=state_file) == {**second, 'reads_this_run': 0}
    assert db.reads == len(ROWS)
    printed = json.dumps([first, second])
    assert 'synthetic-owner' not in printed and not any(row['content'] in printed for row, _ in ROWS)
