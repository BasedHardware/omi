"""Exercise survivor selection through the transaction and both post-commit paths."""

from unittest.mock import Mock, call

import pytest

from database import conversations as db
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_cross_job_assignment import chunk
from tests.unit.test_sync_size_rollover import _many_segments
from utils.batch_pipeline.projection_index import ProjectionIndex
from utils.sync import assignment

KEY = '_sync_skip_search_index_ids'


def raw(cid='a', start=1000):
    return dict(chunk(cid, start), recording=True, terminal_no_derived_effects=True, data_protection_level='standard')


@pytest.fixture
def effects(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(db, '_sync_conversation_search_index', calls.sync)
    monkeypatch.setattr(db, '_delete_conversation_search_index', calls.delete)
    monkeypatch.setattr(db, 'delete_for', Mock(wraps=db.delete_for))
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', calls.invalidate)
    return calls


def assign(store, row, index=None):
    def observe(transaction, planned):
        assert KEY not in planned[0]

    result, created, _ = db.assign_sync_conversation(
        'u', row, firestore_client=store, defer_index=index.defer if index else None, after_assign=observe
    )
    assert KEY not in result
    assert KEY not in store.rows[('users', 'u', 'conversations', result['id'])]
    return result, created


@pytest.mark.parametrize('deferred', [False, True])
def test_create_and_append_skip_only_search(effects, deferred):
    store = StrictFirestore()
    index = ProjectionIndex() if deferred else None
    first, created = assign(store, raw(), index)
    assert created
    second, created = assign(store, raw('b', 1060), index)
    assert not created and second['id'] == first['id']
    assert len(second['transcript_segments']) == 2
    assert effects.mock_calls == [call.invalidate('u'), call.invalidate('u')]
    assert index is None or not index.owed


@pytest.mark.parametrize(
    'patch',
    [
        {'backfill_superseded': True},
        {'v3_backfill_run': 'run'},
        {'terminal_no_derived_effects': False},
        {'terminal_no_derived_effects': 1},
        {'recording': False},
        {'recording': 1},
        {'data_protection_level': 'private'},
        {'deleted': True},
        {'v3_derived': True},
        {},
    ],
)
def test_ambiguous_create_converges(effects, patch):
    row = raw()
    if not patch:
        del row['terminal_no_derived_effects']
    assign(StrictFirestore(), {**row, **patch})
    effects.sync.assert_called_once_with('u', 'a')


@pytest.mark.parametrize('deferred', [False, True])
def test_raw_survivor_still_deletes_new_and_inherited_donors(effects, deferred):
    store = StrictFirestore()
    assign(store, raw())
    assign(store, raw('b', 1240))
    store.rows[('users', 'u', 'conversations', 'b')]['sync_merged_from'] = ['old']
    effects.reset_mock()
    index = ProjectionIndex() if deferred else None
    result, _ = assign(store, raw('bridge', 1120), index)
    assert result['sync_merged_from'] == ['b', 'old']
    if index:
        assert not effects.mock_calls
        assert index.pending['u'][0] == {}
        assert index.flush() == 1
    assert db.delete_for.call_args_list == [call('merge', effects.delete, 'u', cid) for cid in ('b', 'old')]
    assert effects.mock_calls == [call.invalidate('u'), call.delete('u', 'b'), call.delete('u', 'old')]


def test_skip_preserves_queued_survivor(effects):
    index = ProjectionIndex()
    index.defer('u', 'a', ['old'])
    assign(StrictFirestore(), raw(), index)
    effects.invalidate.assert_called_once_with('u')
    assert index.flush() == 1
    effects.sync.assert_called_once_with('u', 'a')
    effects.delete.assert_called_once_with('u', 'old')


@pytest.mark.parametrize('deferred', [False, True])
@pytest.mark.parametrize('ambiguous_part', [0, 1])
def test_rollover_uses_each_plans_own_before_image(monkeypatch, effects, deferred, ambiguous_part):
    # Force a split and model one existing, formerly searchable canonical becoming raw.
    make_plan = assignment._Plan

    def split_plan(*args, **kwargs):
        plan = make_plan(*args, **kwargs)
        if len(plan.kept) > 1:
            return plan._replace(estimated_bytes=assignment.SYNC_CONVERSATION_BYTE_BUDGET + 1)
        if plan.kept == (ambiguous_part,):
            before = dict(plan.result, recording=False)
            store.rows[('users', 'u', 'conversations', plan.canonical)] = before
            return plan._replace(created=False, matched={plan.canonical: before})
        return plan

    monkeypatch.setattr(assignment, '_Plan', split_plan)
    store = StrictFirestore()
    index = ProjectionIndex() if deferred else None
    result, _ = assign(store, {**raw(), **_many_segments(2)}, index)
    [(other, _)] = result['_sync_size_rollover_rows']
    assert KEY not in other
    if index:
        assert index.flush() == 1
    effects.sync.assert_called_once_with('u', (result, other)[ambiguous_part]['id'])
