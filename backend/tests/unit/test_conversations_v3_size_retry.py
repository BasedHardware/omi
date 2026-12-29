"""A settled neighbour in a pending seed's closure can prevent all subsequent Home projection."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from google.api_core.exceptions import InvalidArgument

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_head_set_aside import (
    counted,
    LIST,
    PASSES,
    RUN,
    WHY,
    late_copy,
    switched_on,  # noqa: F401
)
from tests.unit.test_conversations_v3_size_quarantine import C, LEASE, owner  # noqa: F401
from tests.unit.test_conversations_v3_derived_budget import claim, derived
from tests.unit.test_conversations_v3_review import AT, source
from utils.conversations.v3 import Conflict, UnlockedPage, service

SIZE = 'document_too_large'


@pytest.fixture
def indirect(owner):
    rows = owner.rows
    # A settled neighbour in the time query feeds a different, oversized conversation.
    # The head never claimed it. A later, independent recording is waiting six hours away.
    rows[C + 'b']['v3_pending'] = False
    at = AT + timedelta(minutes=15)
    rows[C + 's'] = source(
        's', started_at=at, finished_at=at + timedelta(seconds=10), claims=[claim('dx', at, 10)], v3_pending=False
    )
    rows[C + 'dx'] = derived('dx', at, 10, ['s'])
    owner.state.oversized = 'dx'
    return owner


async def backoffs(rows):
    for _ in range(PASSES):
        rows[LEASE]['v3_backoff_until'] = datetime.now(timezone.utc) - timedelta(minutes=1)
        assert await service.reconcile('u') == 'blocked'
        if rows[LEASE].get(RUN):
            rows[LEASE][RUN]['since'] = datetime.now(timezone.utc) - store.HEAD_SET_ASIDE_SPAN


@pytest.mark.asyncio
async def test_oversize_neighbour_stops_blocking_later_independent_work(indirect, switched_on):
    rows = indirect.rows
    before = {key: deepcopy(rows[C + key]) for key in ('a', 'b', 's', 'da', 'dx')}
    count = counted('oversize_dependency', 'set_aside')
    await backoffs(rows)
    assert counted('oversize_dependency', 'set_aside') == count + 1
    assert indirect.passes == [(['a', 'b', 's'], ['da', 'dx'])] * PASSES
    assert rows[LEASE].get(LIST) == ['a']
    assert not any('/processing_attention_items/' in key for key in rows)
    assert await service.reconcile('u') == 'committed'
    assert indirect.passes[-1] == (['c'], ['dc'])
    assert not rows[C + 'c']['v3_pending']
    assert {key: rows[C + key] for key in before} == before


@pytest.mark.asyncio
@pytest.mark.parametrize('condition', ['unnamed', 'off', 'open', 'pending_sibling', 'deleted_span'])
async def test_no_indirect_run_when_unproven(indirect, switched_on, monkeypatch, condition):
    rows = indirect.rows
    if condition == 'off':
        monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'off')
    elif condition == 'unnamed':
        indirect.state.named = False
    elif condition == 'deleted_span':
        rows[C + 'a']['deleted_spans'] = [claim('da', AT, 5)]
    elif condition == 'open':
        rows[LEASE]['open_id'] = 'dx'
        rows[C + 'dx']['status'] = 'in_progress'
    else:
        rows[C + 'b']['v3_pending'] = True
    await backoffs(rows)
    assert not rows[LEASE].get(LIST) and not rows[LEASE].get(RUN)
    assert store.backoff_state('u')[0] is not None


@pytest.mark.asyncio
@pytest.mark.parametrize('peer', [{}, {'data_protection_level': 'private'}])
async def test_no_size_hold_beside_a_copy_or_unknown_peer(indirect, switched_on, peer):
    rows = indirect.rows
    late_copy(rows, rid='p')
    rows[C + 'p'].update(peer)
    await backoffs(rows)
    assert not rows[LEASE].get(LIST)
    assert rows[C + 'a']['v3_pending'] and rows[C + 'c']['v3_pending']


@pytest.mark.asyncio
async def test_late_copy_after_size_hold_loads_head_again(indirect, switched_on):
    rows = indirect.rows
    await backoffs(rows)
    assert rows[LEASE].get(WHY) == {'a': SIZE}
    late_copy(rows, rid='p')
    assert await service.reconcile('u') == 'blocked'
    assert {'a', 'p'} <= set(indirect.passes[-1][0])
    assert rows[LEASE][WHY] == {'a': store.PULLED_BACK}
    assert rows[C + 'a']['v3_pending'] and rows[C + 'p']['v3_pending']


def test_neighbour_must_be_reached_by_the_actual_load_under_the_same_owner(indirect, switched_on):
    page = UnlockedPage()
    recordings, existing, _ = store.load('u', pending_limit=1, unlocked_page=page, firestore_client=indirect.client)
    error = Conflict(SIZE)
    error.size_commit = recordings, existing, []
    rejection = (
        "Document 'projects/p/databases/main/documents/users/u/conversations/dx' exceeds the maximum allowed size"
    )
    error.__cause__ = InvalidArgument(rejection)
    assert service._quarantine_park(error, 1, page, uid='u') == {'size_head': 'a'}
    assert service._quarantine_park(error, 1, page, uid='v') == {}
    assert service._quarantine_park(error, 1, None, uid='u') == {}
    assert service._quarantine_park(error, 8, page, uid='u') == {}
    page.neighbours.clear()
    assert service._quarantine_park(error, 1, page, uid='u') == {}


@pytest.mark.parametrize('changed', [{'deleted': True}, {'discarded': True}, {'v3_pending': False}])
def test_due_size_check_refuses_a_removed_or_settled_head(indirect, switched_on, changed):
    rows = indirect.rows
    rows[C + 'a'].update(changed)
    assert store._head_check(indirect.client, 'u', 'a', strict=True)[0] == 'unproven'
