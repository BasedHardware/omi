"""Exercise survivor selection through the transaction and both post-commit paths."""

from copy import deepcopy
from unittest.mock import Mock, call

import pytest
from google.api_core.exceptions import Aborted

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
        {'data_protection_level': 'e2ee'},
        {'home_hidden_reason': 'pre_account_untrusted_capture'},
        {'deleted': True},
        {'pre_pairing_quarantined': True},
        {'dream_duplicate_of': 'other'},
        {'v3_owner_deleted': True},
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


@pytest.mark.parametrize(
    'marker', [{'backfill_superseded': True}, {'data_protection_level': 'private'}, {'deleted': True}]
)
def test_ambiguous_before_image_requires_sync(monkeypatch, effects, marker):
    store = StrictFirestore()
    assign(store, raw())
    make_plan = assignment._Plan

    def append_plan(*args, **kwargs):
        # Isolate the before-image guard. Normal admission rejects a deleted target earlier.
        plan = make_plan(*args, **kwargs)
        assert plan.created is False
        before = {**plan.matched[plan.canonical], **marker}
        store.rows[('users', 'u', 'conversations', plan.canonical)] = before
        return plan._replace(matched={plan.canonical: before})

    monkeypatch.setattr(assignment, '_Plan', append_plan)
    result, created = assign(store, raw('b', 1060))
    assert not created and result['id'] == 'a'
    effects.sync.assert_called_once_with('u', 'a')


def test_aborted_raw_append_does_not_skip_retry(monkeypatch, effects):
    store = StrictFirestore()
    assign(store, raw())
    original = deepcopy(store.rows)
    tx = store.transaction()
    tx._max_attempts = 2
    attempts = []
    body = assignment.assign_in_transaction

    def observe(*args, **kwargs):
        planned = body(*args, **kwargs)
        attempts.append(list(kwargs['skip_search_index_ids']))
        return planned

    def commit():
        if len(attempts) == 1:
            # Discard the staged append and expose a concurrent change on SDK retry.
            store.rows = original
            store.rows[('users', 'u', 'conversations', 'a')]['terminal_no_derived_effects'] = False
            tx.has_written = False
            raise Aborted('concurrent update')

    monkeypatch.setattr(assignment, 'assign_in_transaction', observe)
    monkeypatch.setattr(tx, '_commit', commit)
    monkeypatch.setattr(store, 'transaction', lambda **kwargs: tx)
    assign(store, raw('b', 1060))
    assert attempts == [['a'], []]
    effects.sync.assert_called_once_with('u', 'a')


@pytest.mark.parametrize(
    'marker',
    [
        {'backfill_superseded': True},
        {'data_protection_level': 'private'},
        {'data_protection_level': 'e2ee'},
        {'home_hidden_reason': 'pre_account_untrusted_capture'},
    ],
)
def test_append_to_stored_excluded_row(effects, marker):
    store = StrictFirestore()
    assign(store, raw())
    store.rows[('users', 'u', 'conversations', 'a')].update(marker)
    result, created = assign(store, raw('b', 1060))
    assert not created and result['id'] == 'a'
    effects.sync.assert_called_once_with('u', 'a')


def test_created_plan_cannot_hide_a_stored_canonical(monkeypatch, effects):
    store = StrictFirestore()
    assign(store, raw())
    make_plan = assignment._Plan

    def unmatched_plan(*args, **kwargs):
        plan = make_plan(*args, **kwargs)
        assert plan.canonical == 'a' and not plan.created
        return plan._replace(created=True, matched={})

    monkeypatch.setattr(assignment, '_Plan', unmatched_plan)
    assign(store, raw('b', 1060))
    effects.sync.assert_called_once_with('u', 'a')
