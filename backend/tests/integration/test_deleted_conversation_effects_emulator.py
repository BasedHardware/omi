"""Nothing is written for, or owed to, a conversation whose delete stopped after its marker, on a real database.

A delete commits the marker `users/{uid}/deleted_conversations/{id}` first. If it stops there, the row looks
live. Every write below must read the marker in its own transaction.

Run: firebase emulators:exec --only firestore --project demo-deleted-effects \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-deleted-effects ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest tests/integration/test_deleted_conversation_effects_emulator.py"
"""

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import _client, action_item_refresh, action_items, conversations as conversations_db
from database import (
    conversations_v3 as store,
    conversations_v3_leases as leases,
    conversations_v3_processing as writers,
)
from database import finalization_tasks, summary_ready_push
from database.conversation_effect_fence import ConversationEffectSourceChanged, UndeletedConversation
from tests.integration.test_conversations_v3_fewer_requests_firestore import Arm, DAY, recording
from utils.conversations.v3 import created

CID = 'synthetic'
TASK = {'description': 'Synthetic task', 'conversation_id': CID, 'completed': False}
SUMMARY = {'title': 'Synthetic title', 'overview': 'Synthetic overview'}


@pytest.fixture
def arm(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')
    for key, value in {
        'OMI_V3_OUTLINE_POLICY': 'off',
        'LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX': 'off',
        'CONVERSATIONS_V3_TASKS_URL': 'https://tasks.example.test',
        'CONVERSATIONS_V3_STAGE': 'all',
        'FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED': 'false',
    }.items():
        monkeypatch.setenv(key, value)
    from config import conversations_v3 as v3_config

    monkeypatch.setattr(v3_config.client_capability, 'capable_cached', lambda uid: True)
    client = _client.get_firestore_client()
    user = client.collection('users').document('deleted-effects-' + uuid4().hex[:12])
    user.set({'time_zone': 'UTC', 'private_cloud_sync_enabled': True, 'data_protection_level': 'standard'})
    try:
        yield Arm(client, user, '')
    finally:
        client.recursive_delete(user)


def mark(arm, cid=CID):
    """The state a delete leaves when it stops after its first commit."""
    arm.user.collection('deleted_conversations').document(cid).set({'conversation_id': cid})


def stored(arm, cid):
    return arm.coll.document(cid).get().to_dict()


def persist(arm, cid, **fields):
    return conversations_db.persist_processing_result_with_lifecycle(
        arm.user.id, {'id': cid, 'status': 'completed', 'structured': SUMMARY, **fields}
    )


async def card(arm, monkeypatch):
    """One conversation built by the real pass. It owes its summary and, after that, its created event."""
    # Its words are ready now. A card whose words waited for over a day is saved without a delivery.
    now = datetime.now(timezone.utc)
    arm.coll.document('recording').set(recording('recording', DAY, 20, v3_pending_since=now))
    await arm.run(monkeypatch)
    (cid,) = [d.id for d in arm.coll.stream() if d.to_dict().get('v3_derived')]
    row = store.decode_row(arm.user.id, arm.coll.document(cid).get())
    assert row['v3_process_pending']
    token = leases.acquire(arm.user.id, 'summary-' + cid, firestore_client=arm.client)
    return cid, row, token


def begin(arm, row, token):
    return writers.begin_processing(arm.user.id, row, token, firestore_client=arm.client)


def settle(arm, cid, row, token):
    return writers.settle_processing(
        arm.user.id,
        cid,
        token,
        row.get('sync_content_revision'),
        row['finished_at'],
        notes=True,
        firestore_client=arm.client,
    )


@pytest.fixture
def sent(monkeypatch):
    deliveries = []

    async def trigger(_uid, conversation, **_kwargs):
        deliveries.append(conversation.id)

    monkeypatch.setattr(created, 'trigger_external_integrations', trigger)
    monkeypatch.setattr(created, 'conversation_created_webhook', AsyncMock(), raising=False)
    monkeypatch.setattr(created, 'enqueue', lambda *a, **k: None)
    return deliveries


@pytest.mark.asyncio
async def test_an_ordinary_conversation_is_summarised_and_delivered(arm, monkeypatch, sent):
    cid, row, token = await card(arm, monkeypatch)
    assert begin(arm, row, token) is True
    assert persist(arm, cid, sync_content_revision=stored(arm, cid).get('sync_content_revision'))
    assert stored(arm, cid)['structured']['overview'] == SUMMARY['overview']
    assert settle(arm, cid, row, token)
    await created.deliver(arm.user.id)
    assert sent == [cid]


@pytest.mark.asyncio
async def test_deleted_before_the_summary_it_is_no_longer_owed(arm, monkeypatch):
    cid, row, token = await card(arm, monkeypatch)
    mark(arm, cid)
    assert begin(arm, row, token) is writers.TERMINAL
    after = stored(arm, cid)
    assert (after['v3_process_pending'], after['tile_state'], after['summary_retryable']) == (False, 'done', False)


@pytest.mark.asyncio
async def test_deleted_during_the_summary_nothing_is_stored_or_sent(arm, monkeypatch, sent):
    cid, row, token = await card(arm, monkeypatch)
    begin(arm, row, token)
    mark(arm, cid)
    before = stored(arm, cid)
    assert not persist(arm, cid, sync_content_revision=before.get('sync_content_revision'))
    assert stored(arm, cid) == before
    settle(arm, cid, row, token)
    await created.deliver(arm.user.id)
    assert sent == [] and not stored(arm, cid).get('v3_created_pending')


def legacy(arm, cid=CID, **fields):
    row = {
        k: v for k, v in recording(cid, DAY, 4).items() if not k.startswith('v3_') and k not in ('recording', 'claims')
    }
    arm.coll.document(cid).set({**row, 'structured': {}, 'sync_content_revision': 'r1', **fields})


def test_a_merge_survivor_keeps_its_summary_and_tasks(arm):
    """A merge marks only what its sources had absorbed earlier. The new conversation has its own id, unmarked."""
    mark(arm, 'absorbed-earlier')
    legacy(arm, sync_merged_from=['absorbed-earlier'])
    assert persist(arm, CID, sync_content_revision='r1')
    assert stored(arm, CID)['structured']['title'] == SUMMARY['title']
    assert action_item_refresh.replace(arm.user.id, CID, [dict(TASK)]).created


def tasks(arm):
    return [d.to_dict() for d in arm.user.collection('action_items').stream()]


@pytest.mark.parametrize('deleted', [False, True])
def test_task_writes_read_the_marker(arm, deleted):
    legacy(arm, finalization_job_id='job', **{finalization_tasks.PENDING_JOB: 'job'})
    action_items.create_action_items_batch(arm.user.id, [{**TASK, 'source': 'conversation'}])
    before = tasks(arm)
    if deleted:
        mark(arm)
    first = action_item_refresh.replace(arm.user.id, CID, [{**TASK, 'description': 'A synthetic replacement'}])
    second = finalization_tasks.commit_capture(arm.user.id, CID, 'job', [{**TASK, 'description': 'First capture'}])
    if deleted:
        assert first == second == action_item_refresh.Rewrite()
        assert tasks(arm) == before
        assert stored(arm, CID)[finalization_tasks.PENDING_JOB] == 'job'
    else:
        assert len(first.created) == len(first.removed) == len(second.created) == 1
        assert before[0]['description'] not in [task['description'] for task in tasks(arm)]
        assert stored(arm, CID)[finalization_tasks.PENDING_JOB] is None


def test_an_unreadable_marker_keeps_the_old_tasks(arm, monkeypatch):
    """The rewrite removes and adds in one commit, and the marker is read in it."""
    legacy(arm)
    action_items.create_action_items_batch(arm.user.id, [{**TASK, 'source': 'conversation'}])
    before = tasks(arm)

    def unreadable(*_args):
        raise ServiceUnavailable('down')

    monkeypatch.setattr(action_item_refresh, 'conversation_tombstoned', unreadable)
    with pytest.raises(ServiceUnavailable):
        action_item_refresh.replace(arm.user.id, CID, [{**TASK, 'description': 'A synthetic replacement'}])
    assert tasks(arm) == before


def test_a_refresh_adds_tasks_only_to_a_live_conversation(arm):
    legacy(arm)
    action_items.create_action_items_batch(arm.user.id, [dict(TASK)])
    another = [{**TASK, 'description': 'Another synthetic task'}]
    assert action_item_refresh.reconcile(arm.user.id, CID, another, expected_revision='r1')['pending']
    before = tasks(arm)
    mark(arm)
    with pytest.raises(action_item_refresh.RefreshConversationUnavailable):
        action_item_refresh.reconcile(
            arm.user.id, CID, [{**TASK, 'description': 'A third synthetic task'}], expected_revision='r1'
        )
    assert tasks(arm) == before


def test_the_summary_ready_push_finds_no_marked_conversation(arm):
    legacy(arm)
    assert summary_ready_push.get_early_conversation(arm.user.id, CID)
    mark(arm)
    assert summary_ready_push.get_early_conversation(arm.user.id, CID) is None


@pytest.mark.parametrize('deleted', [False, True])
def test_the_memory_and_goal_authority_ends_with_the_marker(arm, deleted):
    """Later speech or an edit changes the row, not this authority; only a delete ends it."""
    legacy(arm)
    if deleted:
        mark(arm)
    arm.coll.document(CID).update({'sync_content_revision': 'r2', 'finished_at': DAY + timedelta(hours=1)})
    transaction = arm.client.transaction()
    transaction._begin()
    try:
        if deleted:
            with pytest.raises(ConversationEffectSourceChanged):
                UndeletedConversation(CID).validate(transaction, arm.client, arm.user.id)
        else:
            UndeletedConversation(CID).validate(transaction, arm.client, arm.user.id)
    finally:
        transaction._rollback()
