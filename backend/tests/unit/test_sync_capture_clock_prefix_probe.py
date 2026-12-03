"""SCA-6365: one prefix probe before the per-scope capture-clock BatchGet.

The real SDK bounds, read attribution and the race with a concurrent writer are
proven against the emulator in
``tests/integration/test_sync_capture_clock_prefix_probe_emulator.py``.
"""

import pytest
from google.cloud.firestore_v1.base_query import FieldFilter

from database import sync_capture_clock as anchors
from tests.unit.fixtures.strict_firestore_transaction import InvalidFirestoreValueError, StrictFirestore

UID = 'synthetic'
SCOPES = ['a' * 64, 'b' * 64, 'c' * 64]


class CountingStore(StrictFirestore):
    def __init__(self, rows=None):
        super().__init__(rows)
        self.batch_gets: list[int] = []

    def get_all(self, references, **kwargs):
        self.batch_gets.append(len(references))
        return super().get_all(references, **kwargs)


def _row(scope, **data):
    return ('users', UID, 'sync_assignment', f'capture-clock-{scope}'), data


@pytest.fixture
def store(monkeypatch):
    monkeypatch.delenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, raising=False)

    def build(*rows):
        db = CountingStore(dict(rows))
        monkeypatch.setattr(anchors, 'get_firestore_client', lambda: db)
        return db

    return build


@pytest.mark.parametrize(
    'value,enabled', [(None, False), ('true', True), ('1', True), ('junk', False), ('false', False), ('0', False)]
)
def test_probe_switch_is_default_off(monkeypatch, value, enabled):
    if value is None:
        monkeypatch.delenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, raising=False)
    else:
        monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, value)
    assert anchors.prefix_probe_enabled() is enabled


def test_no_anchor_skips_the_batchget(store, monkeypatch):
    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, 'true')
    db = store((('users', UID, 'sync_assignment', 'recent'), {'synthetic': True}))
    assert anchors.retained_offsets(UID, SCOPES) == {}
    assert db.batch_gets == []


@pytest.mark.parametrize('value', [None, 'false'])
def test_switch_off_uses_the_batchget(store, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, value)
    db = store()
    assert anchors.retained_offsets(UID, SCOPES) == {}
    assert db.batch_gets == [len(SCOPES)]


@pytest.mark.parametrize('enabled', ['true', 'false'])
def test_anchor_is_found_with_the_same_batchget(store, monkeypatch, enabled):
    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, enabled)
    db = store(_row(SCOPES[1], version=1, offset=12.5))
    assert anchors.retained_offsets(UID, SCOPES) == {SCOPES[1]: 12.5}
    assert db.batch_gets == [len(SCOPES)]


@pytest.mark.parametrize('enabled', ['true', 'false'])
def test_malformed_anchor_still_raises(store, monkeypatch, enabled):
    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, enabled)
    store(_row(SCOPES[0], version=1, offset=float('nan')))
    with pytest.raises(ValueError, match='invalid retained capture-clock anchor'):
        anchors.retained_offsets(UID, SCOPES)


def test_empty_scopes_read_nothing(store):
    db = store()
    assert anchors.retained_offsets(UID, []) == {}
    assert db.batch_gets == []


def test_strict_double_rejects_a_bare_string_document_id_bound():
    collection = StrictFirestore().collection('users').document(UID).collection('sync_assignment')
    with pytest.raises(InvalidFirestoreValueError, match='must be a Key'):
        collection.where(filter=FieldFilter('__name__', '>=', 'capture-clock-'))
