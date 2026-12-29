"""The daily playback check: which recordings it counts and what it calls missing."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from utils import playback_check
from utils.batch_pipeline.record_seal_budget import SweepBudget

NOW = datetime(2026, 12, 26, 9, tzinfo=timezone.utc)


def part(start, end):
    return {'chunk_timestamps': [start], 'chunk_spans': [{'start': start, 'end': end}]}


class Client:
    def __init__(self, rows, cards=None):
        self.rows, self.cards = rows, cards or {}

    def collection_group(self, name):
        assert name == 'conversations'
        query = MagicMock()
        for method in ('where', 'order_by', 'select', 'limit'):
            getattr(query, method).return_value = query
        query.stream.side_effect = lambda **_: iter(self.rows)
        return query

    def collection(self, _):
        return SimpleNamespace(document=lambda _: SimpleNamespace(collection=lambda _: self))

    def document(self, name):
        return name

    def get_all(self, names, **_):
        return [SimpleNamespace(exists=name in self.cards, to_dict=lambda n=name: self.cards.get(n)) for name in names]


def snapshot(cid, **row):
    owner = SimpleNamespace(parent=SimpleNamespace(id='u'))
    return SimpleNamespace(id=cid, reference=SimpleNamespace(path=cid, parent=owner), to_dict=lambda: row)


@pytest.fixture
def stored(monkeypatch):
    """cid -> (saved list, stored audio)"""
    audio = {}

    def discover(uid, cid):
        saved, found = audio[cid]
        return saved, found, [SimpleNamespace(model_dump=lambda p=p: p) for p in found], True

    monkeypatch.setattr(playback_check, 'discover', discover)
    return audio


@pytest.fixture(autouse=True)
def held(monkeypatch):
    """Recordings that the account setting, a deletion or a privacy hold keeps from being listed."""
    cids = set()
    monkeypatch.setattr(playback_check.jobs, 'preflight_projection', lambda uid, cid, **_: cid not in cids)
    return cids


def test_a_held_recording_is_not_listed(monkeypatch, held):
    held.add('c')
    monkeypatch.setattr(playback_check, 'discover', MagicMock(side_effect=AssertionError('must not list')))
    assert check([snapshot('c')]) == {}


def check(rows, cards=None):
    report = {}
    playback_check.run(client=Client(rows, cards), budget=SweepBudget(60), report=report, now=NOW, seed=1)
    return {key: value for key, value in report['results'].items() if value}


def test_each_recording_is_counted_once_by_what_is_wrong(stored):
    stored.update(
        good=([part(0, 60)], [part(0, 60)]),
        none=([], [part(0, 60)]),
        blip=([], [part(0, 0.5)]),
        tail=([part(0, 60)], [part(0, 60), part(60, 90)]),
        short=([part(0, 60)], [part(0, 60), part(60, 63)]),
        lost=([], []),
    )
    rows = [snapshot(cid, has_content=True) for cid in stored]
    assert check(rows) == {'checked': 6, 'no_player': 1, 'missing_audio': 1, 'words_without_audio': 1}
    values = {s.labels['result']: s.value for s in playback_check.CHECKED.collect()[0].samples}
    assert values['no_player'] == 1 and values['error'] == 0


def test_a_card_without_its_recordings_audio_has_its_own_line(stored):
    whole = [part(0, 60)]
    stored.update(a=(whole, whole), b=(whole, whole), c=(whole, whole))
    rows = [snapshot(cid, recording=True, claims=[{'conversation_id': f'card-{cid}'}]) for cid in 'abc']
    cards = {
        'card-a': {'recording_pieces': [{'recording_id': 'a'}]},
        'card-b': {'recording_pieces': []},
        'card-c': {'recording_pieces': [], 'deleted': True},
    }
    assert check(rows, cards) == {'checked': 3, 'card_without_player': 1}


@pytest.mark.parametrize(
    'row',
    [
        {'deleted': True},
        {'discarded': True},
        {'private_cloud_sync_enabled': False},
        {'uses_custom_stt': True},
        {'v3_derived': True},
        {'v3_pending': True},
    ],
)
def test_rows_that_owe_no_audio_are_not_listed(monkeypatch, row):
    monkeypatch.setattr(playback_check, 'discover', MagicMock(side_effect=AssertionError('must not list')))
    assert check([snapshot('c', **row)]) == {}


def test_a_failed_listing_is_an_error_not_a_checked_recording(monkeypatch, caplog):
    monkeypatch.setattr(playback_check, 'discover', MagicMock(side_effect=OSError('private path')))
    assert check([snapshot('c')]) == {'error': 1}
    assert 'private' not in caplog.text


def test_a_partial_listing_is_an_error_not_a_checked_recording(monkeypatch):
    monkeypatch.setattr(playback_check, 'discover', MagicMock(return_value=([], [], [], False)))
    assert check([snapshot('c')]) == {'error': 1}
