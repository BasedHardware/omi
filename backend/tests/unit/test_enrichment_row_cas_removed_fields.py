"""The outbox CAS against a store that merges updates, as Firestore does: a removed field must really go."""

from copy import deepcopy
from types import SimpleNamespace

from google.cloud import firestore
import pytest

from tests.unit.test_sync_reprocess_coalesce import state  # noqa: F401
from utils.enrichment import row_cas
from utils.sync import reprocess

KEY = reprocess.key('u', 'c')


class _MergingRow:
    """One document reference whose ``update`` keeps every field the caller does not name."""

    def __init__(self):
        self.row = None

    def get(self):
        return SimpleNamespace(
            id=KEY,
            exists=self.row is not None,
            to_dict=lambda: deepcopy(self.row),
            update_time=firestore.SERVER_TIMESTAMP,
        )

    def create(self, data):
        self.row = deepcopy(data)

    def update(self, data, option=None):
        merged = {**self.row, **deepcopy(data)}
        self.row = {field: value for field, value in merged.items() if value is not firestore.DELETE_FIELD}


@pytest.fixture
def outbox(state, monkeypatch):  # noqa: F811
    reference, wakes = _MergingRow(), []
    query = SimpleNamespace(document=lambda _id: reference, stream=lambda **_kw: [reference.get()])
    query.where = query.order_by = query.limit = lambda *_a, **_kw: query
    client = SimpleNamespace(collection=lambda _name: query)
    # deepcopy would hand back a different sentinel object.
    monkeypatch.setattr(type(firestore.DELETE_FIELD), '__deepcopy__', lambda self, _memo: self, raising=False)
    monkeypatch.setattr(firestore, 'LastUpdateOption', lambda value: value)
    monkeypatch.setattr(
        row_cas,
        '_write_live_binding',
        lambda _client, ref, _uid, row, update_time: ref.create(row) if update_time is None else ref.update(row),
    )
    monkeypatch.setattr(
        reprocess, '_mutate', lambda key, operation, **kw: row_cas.compare_and_swap(client, key, operation, **kw)
    )
    monkeypatch.setattr(reprocess, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(reprocess, '_enqueue', lambda row: wakes.append(reprocess._task_name(row)))
    monkeypatch.setattr(reprocess, '_wake_exists', lambda row: reprocess._task_name(row) in wakes)
    return reference, wakes


def test_a_replaced_repair_wake_is_found_by_the_next_sweep(outbox, monkeypatch):
    monkeypatch.setenv('FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED', 'true')
    reference, wakes = outbox
    reprocess.mark('u', 'c', 'en', now=0)
    reference.row['wake_generation'] = 1  # summary-debt repair admitted it, and that wake was lost
    wakes.clear()

    assert reprocess.sweep(now=240)['repaired'] == 1
    token = reference.row['task_token']
    # The replacement is queued under its plain name. Later sweeps must leave it alone.
    assert wakes == [f'sr-{KEY}-{token}']
    for now in (600, 1000, 1400):
        assert reprocess.sweep(now=now)['repaired'] == 0
    assert reference.row['task_token'] == token and len(wakes) == 1


def test_new_speech_clears_a_custody_hold_from_the_stored_row(outbox):
    reference, _wakes = outbox
    reprocess.mark('u', 'c', 'en', now=0)
    reference.row.update(
        dormant=True, due_at=None, held_reason='v3_custody_conflict', held_at=1, v3_custody_defers=2, merge_hold=True
    )

    reprocess.mark('u', 'c', 'en', now=100)
    assert reference.row['dormant'] is False
    assert not {'held_reason', 'held_at', 'v3_custody_defers', 'merge_hold'} & set(reference.row)
