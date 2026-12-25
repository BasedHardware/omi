"""Only the unrelated backlog may pass a group that plans one tombstoned id."""

import hashlib
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from config import rollout_cohorts
from database import conversations_v3 as store
from tests.unit.test_conversations_v3_head_set_aside import (
    AT,
    C,
    DELETED,
    LEASE,
    LIST,
    PASSES,
    RUN,
    SOURCES,
    WHY,
    budget_group,
    frozen,
    late_copy,
    owner,  # noqa: F401 - fixture
    ripen,
    run_out,
    switched_on,  # noqa: F401 - fixture
    window,
)
from utils.conversations.v3 import Conflict, UnlockedPage, service

FLAG = 'CONVERSATIONS_V3_DELETED_TARGET_OWNER_KEY'
TOMBSTONE = '/users/u/deleted_conversations/x'


@pytest.fixture
def pair(frozen, budget_group, monkeypatch):
    monkeypatch.setenv(FLAG, hashlib.sha256(b'u').hexdigest())
    monkeypatch.setattr(store, 'DERIVED_LIMIT', 1024)
    rows = frozen.rows
    rows[TOMBSTONE] = {'conversation_id': 'x'}
    for i in range(3):
        del rows[C + f'a{i}']
    del rows[C + 'a']['claims']
    rows[C + 'a']['finished_at'] = AT + timedelta(seconds=10)
    return frozen


def rejection(pair, revisions):
    recordings = {rid: {**pair.rows[C + rid], '_v3_revision': revisions[rid]} for rid in 'ab'}
    planned = {
        **window('x', 'a', 'b'),
        'status': 'processing',
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=15),
        'transcript_segments': [],
        'structured': {},
    }
    with pytest.raises(Conflict, match='^target_deleted$') as raised:
        store.commit_projection('u', 'token', recordings, {}, [planned], [], firestore_client=pair.strict)
    return raised.value


@pytest.mark.asyncio
async def test_only_an_independent_seed_can_commit(pair, budget_group, monkeypatch):
    rows = pair.rows
    # Distinct speech in one stretch. Identical phrases would be deduplicated by the real planner.
    rows[C + 'b']['transcript_segments'][0].update(text='a second synthetic sentence', start=5, end=10)
    before = {k: deepcopy(rows[k]) for k in (C + 'a', C + 'b')}
    monkeypatch.setattr(
        store,
        'decode_row',
        lambda uid, snap: {**snap.to_dict(), '_v3_revision': snap.update_time} if snap.exists else None,
    )
    normal = service._commit
    targets = set()

    def commit(uid, token, recordings, existing, planned, cache, **kwargs):
        if not recordings.keys() & {'a', 'b'}:
            return normal(uid, token, recordings, existing, planned, cache, **kwargs)
        # Delete intent arrives after planning, before the real projection transaction.
        (target,) = [row['id'] for row in planned if set(row.get('v3_recording_ids') or ()) == {'a', 'b'}]
        targets.add(target)
        rows.setdefault('/users/u/deleted_conversations/' + target, {'conversation_id': target})
        return store.commit_projection(
            uid, token, recordings, existing, planned, cache, firestore_client=pair.strict, **kwargs
        )

    monkeypatch.setattr(service, '_commit', commit)
    assert await pair.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    assert LIST not in rows[LEASE]
    ripen(rows[LEASE])
    assert await pair.run(1) == ['blocked']
    assert rows[LEASE][WHY] == dict.fromkeys('ab', store.DELETED_GROUP)
    assert await service.reconcile('u') == 'committed'
    assert pair.passes == [(['c'], ['dc'])] and not rows[C + 'c']['v3_pending']
    (target,) = targets
    assert rows['/users/u/deleted_conversations/' + target] == {'conversation_id': target}
    assert all(rows[k] == before[k] for k in before) and C + target not in rows

    # A new source touching just the tail of the second member cannot publish the deleted speech.
    late_copy(rows, 'd', seconds=24)
    with pytest.raises(Conflict, match='^target_deleted$'):
        store.load('u', unlocked_page=UnlockedPage(), firestore_client=pair.client)
    assert rows[C + 'd']['v3_pending'] and all(rows[k] == before[k] for k in before)
    for other in ('', '*', hashlib.sha256(b'other').hexdigest()):
        monkeypatch.setenv(FLAG, other)
        assert not store.size_quarantined('u')


def test_off_and_on_open_cannot_authorize_a_group(pair, budget_group, monkeypatch):
    group = rejection(pair, budget_group).deleted_group
    assert store.record_blocked('u', 'token', DELETED, on_open=True, deleted_group=group)
    assert RUN not in pair.rows[LEASE]
    monkeypatch.delenv(FLAG)
    error = rejection(pair, budget_group)
    assert error.head is None and error.deleted_group is None
    assert service._quarantine_park(error, 32, UnlockedPage(pending_ids=('a', 'b'))) == {}


@pytest.mark.parametrize(
    'change',
    [
        {'status': 'in_progress'},
        {'claims': [{'conversation_id': 'another'}]},
        {'v3_pending': False},
        {'deleted_spans': [{}]},
        {'v3_audio_purge_pending': True},
        {'v3_audio_erased': True},
        {'pre_pairing_quarantined': True},
        {'deleted': True},
        {'_v3_unreadable': True},
        {'v3_pending_since': None},
        {'_v3_revision': datetime.now(timezone.utc)},
    ],
)
def test_every_member_must_be_stable_and_free_of_claims(pair, budget_group, change):
    sources = {rid: {**pair.rows[C + rid], '_v3_revision': budget_group[rid]} for rid in 'ab'}
    sources['b'].update(change)
    assert (
        store._deleted_group({'x'}, ('a', 'b'), [window('x', 'a', 'b')], {}, sources, datetime.now(timezone.utc))
        is None
    )


@pytest.mark.parametrize(
    'race', ['changed', 'settled', 'restored', 'missing_tombstone', 'overlap', 'truncated', 'full', 'new_target']
)
def test_evidence_gap_blocks_the_entire_group(pair, budget_group, race, monkeypatch):
    rows = pair.rows
    error = rejection(pair, budget_group)
    page = UnlockedPage(pending_ids=('a', 'b'))
    kwargs = service._quarantine_park(error, 32, page)
    for _ in range(PASSES - 1):
        assert store.record_blocked('u', 'token', DELETED, **kwargs)
    ripen(rows[LEASE])
    if race in ('changed', 'settled'):
        get = pair.strict.get_all

        def edit(refs, *, field_paths=None, transaction=None):
            if transaction:
                if race == 'changed':
                    budget_group['b'] += timedelta(seconds=1)
                else:
                    rows[C + 'b']['v3_pending'] = False
            return get(refs, field_paths=field_paths, transaction=transaction)

        monkeypatch.setattr(pair.strict, 'get_all', edit)
    elif race == 'restored':
        rows[C + 'x'] = {'id': 'x'}
    elif race == 'missing_tombstone':
        del rows[TOMBSTONE]
    elif race == 'overlap':
        late_copy(rows, 'd', seconds=24)
    elif race == 'truncated':
        monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 0)
    elif race == 'full':
        monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 1)
    else:
        rows[LEASE][RUN]['group']['target'] = 'other'
    assert store.record_blocked('u', 'token', DELETED, **kwargs)
    assert not rows[LEASE].get(LIST) and rows[C + 'a']['v3_pending']
    if race == 'new_target':
        assert rows[LEASE][RUN]['passes'] == 1


@pytest.mark.parametrize('gap, joined', [(timedelta(seconds=30), True), (timedelta(minutes=16), False)])
def test_a_recording_that_the_builder_could_join_keeps_the_group_from_being_held(pair, budget_group, gap, joined):
    """It may be the rest of the deleted conversation, so it must not get a card while the group is held."""
    rows = pair.rows
    error = rejection(pair, budget_group)
    kwargs = service._quarantine_park(error, 32, UnlockedPage(pending_ids=('a', 'b')))
    for _ in range(PASSES - 1):
        assert store.record_blocked('u', 'token', DELETED, **kwargs)
    ripen(rows[LEASE])
    ends = max(store._speech_span(rows[C + rid])[1] for rid in 'ab')
    late_copy(rows, 'd', seconds=10)
    rows[C + 'd'].update(started_at=ends + gap, finished_at=ends + gap + timedelta(seconds=10))
    assert store.record_blocked('u', 'token', DELETED, **kwargs)
    assert bool(rows[LEASE].get(LIST)) is not joined

    sources = {rid: {**rows[C + rid], '_v3_revision': budget_group.get(rid)} for rid in 'abd'}
    group = store._deleted_group({'x'}, ('a', 'b'), [window('x', 'a', 'b')], {}, sources, datetime.now(timezone.utc))
    assert (group is None) is joined


@pytest.mark.parametrize('gap', ['separate', 'shared', 'other_target', 'partial', 'absent', 'other_overlap'])
def test_one_new_window_must_own_the_entire_connected_group(pair, budget_group, gap):
    sources = {rid: {**pair.rows[C + rid], '_v3_revision': budget_group[rid]} for rid in 'ab'}
    planned = [window('x', 'a', 'b')]
    gone = {'x'}
    if gap == 'separate':
        sources['b'].update(started_at=AT + timedelta(hours=1), finished_at=AT + timedelta(hours=2))
    elif gap == 'shared':
        planned.append(window('y', 'a'))
    elif gap == 'other_target':
        gone.add('y')
    elif gap == 'partial':
        planned[0]['v3_recording_ids'] = ['a']
    elif gap == 'absent':
        del sources['b']
    else:
        sources['c'] = dict(sources['a'], id='c', v3_pending=False)
    assert store._deleted_group(gone, ('a', 'b'), planned, {}, sources, datetime.now(timezone.utc)) is None


def test_every_member_must_be_a_seed_without_competing_roots(pair, budget_group):
    error = rejection(pair, budget_group)
    for page in (
        None,
        UnlockedPage(pending_ids=('a',)),
        UnlockedPage(pending_ids=('a', 'b'), independent=frozenset({'a'})),
        UnlockedPage(pending_ids=('a', 'b'), quarantined=frozenset({'b'})),
    ):
        assert service._quarantine_park(error, 32, page) == {}


@pytest.mark.parametrize('budget_on', [False, True])
@pytest.mark.parametrize('deleted_on', [False, True])
@pytest.mark.parametrize('reason', [DELETED, SOURCES])
def test_overlapping_groups_require_their_own_switch(pair, budget_group, monkeypatch, budget_on, deleted_on, reason):
    if not deleted_on:
        monkeypatch.delenv(FLAG)
    monkeypatch.setattr(
        rollout_cohorts, '_membership_resolver', lambda uid, name, **kw: budget_on and name == 'v3-budget-groups'
    )
    # The second source ends after the first. The budget path must prove the extended window.
    lease = pair.rows[LEASE]
    if reason == SOURCES:
        run_out(lease, reason=reason)
        expected = SOURCES if budget_on else None
    else:
        conflict = rejection(pair, budget_group)
        kwargs = service._quarantine_park(conflict, 32, UnlockedPage(pending_ids=('a', 'b')))
        for _ in range(PASSES - 1):
            assert store.record_blocked('u', 'token', reason, **kwargs)
        if deleted_on:
            ripen(lease)
        assert store.record_blocked('u', 'token', reason, **kwargs)
        expected = store.DELETED_GROUP if deleted_on else None
    assert lease.get(WHY, {}) == (dict.fromkeys('ab', expected) if expected else {})
    assert all(pair.rows[C + rid]['v3_pending'] for rid in 'ab')
    assert TOMBSTONE in pair.rows and C + 'x' not in pair.rows
