"""Actual server hooks exercise the transactional first-event reducer."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import database.action_items as tasks
import database.chat as chat
from database import proactivity as ledger
from database import proactivity_producers as mapping
from tests.support.synthetic_proactivity_producers import synthetic_producers  # noqa: F401
from tests.unit.test_proactivity_v2_budget import NOW, store
from tests.unit.test_proactivity_v2_ledger import outcome, ready


def query_for(store, item):
    return SimpleNamespace(
        stream=lambda: [SimpleNamespace(to_dict=lambda: store.rows[('users', 'u', ledger.ITEMS, item['item_id'])])]
    )


def test_first_mentor_thread_reply_within_24h_credited_once(store, monkeypatch):
    item = ready(store, producer='conversation_mentor_v2')
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    ledger.record_mentor_chat(
        uid='u',
        item_id=item['item_id'],
        claim_token=item['claim_token'],
        status='persisted',
        message_id='chat-message',
        firestore_client=store,
        now=NOW,
    )
    monkeypatch.setattr(mapping, 'utc_now', lambda: NOW + timedelta(minutes=2))
    monkeypatch.setattr(mapping, 'recent_mentor_query', lambda *args: query_for(store, item))
    mapping.record_mentor_reply('u', firestore_client=store)
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    original = dict(row['outcomes']['replied'])
    mapping.record_mentor_reply('u', firestore_client=store)
    assert row['acted_24h'] and row['delivered']
    assert row['outcomes']['replied'] == original


def test_mentor_reply_after_24h_no_credit(store, monkeypatch):
    item = ready(store, producer='conversation_mentor_v2')
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    ledger.record_mentor_chat(
        uid='u',
        item_id=item['item_id'],
        claim_token=item['claim_token'],
        status='persisted',
        message_id='chat-message',
        firestore_client=store,
        now=NOW,
    )
    monkeypatch.setattr(mapping, 'utc_now', lambda: NOW + timedelta(hours=24, seconds=1))
    monkeypatch.setattr(mapping, 'recent_mentor_query', lambda *args: query_for(store, item))
    mapping.record_mentor_reply('u', firestore_client=store)
    assert not row['acted_24h']


def test_task_completed_after_feed_exposure_credited(store, monkeypatch):
    item = ready(store)
    outcome(store, item, 'shown')
    monkeypatch.setattr(mapping, 'utc_now', lambda: NOW + timedelta(minutes=2))
    monkeypatch.setattr(mapping, 'task_items_query', lambda *args: query_for(store, item))
    mapping.record_task_completion('u', 'a', firestore_client=store)
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    assert row['acted_24h']
    assert row['outcomes']['accepted']['surface'] == 'server'


def test_completion_before_exposure_cannot_gain_credit_on_retry(store, monkeypatch):
    item = ready(store)
    monkeypatch.setattr(mapping, 'utc_now', lambda: NOW)
    monkeypatch.setattr(mapping, 'task_items_query', lambda *args: query_for(store, item))
    mapping.record_task_completion('u', 'a', firestore_client=store)
    outcome(store, item, 'shown', now=NOW + timedelta(minutes=1))
    mapping.record_task_completion('u', 'a', firestore_client=store)
    assert not store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]['acted_24h']


def test_followup_publish_source_guard_checks_inside_transaction(store):
    import pytest
    from config.proactivity_v2 import ProactivityDenied
    from tests.unit.test_proactivity_v2_budget import claim

    item = claim(store)
    store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]['cost_status'] = 'estimated'
    store.rows[('users', 'u', 'action_items', 'a')]['completed'] = True
    with pytest.raises(ProactivityDenied, match='source_changed'):
        ledger.publish_item(
            uid='u',
            item_id=item['item_id'],
            claim_token=item['claim_token'],
            encrypted_content='ciphertext',
            source_guard={'completed': False},
            firestore_client=store,
            now=NOW,
        )
    assert store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]['state'] == 'claimed'


def test_canonical_mentor_human_persistence_observes_after_commit(monkeypatch):
    import inspect

    events = []
    messages = SimpleNamespace(add=lambda payload: events.append('persisted'))
    owner = SimpleNamespace(collection=lambda name: messages)
    monkeypatch.setattr(
        chat, 'db', SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda uid: owner))
    )
    monkeypatch.setattr(mapping, 'record_mentor_reply', lambda uid, **kwargs: events.append('observed'))
    # Exercise the persistence body; encryption/plan wrappers have independent contract coverage.
    inspect.unwrap(chat.add_message)('u', {'memories': [], 'sender': 'human', 'plugin_id': 'mentor'})
    assert events == ['persisted', 'observed']


def test_canonical_task_completion_observation_is_post_commit(monkeypatch):
    saved, events = {}, []
    document = SimpleNamespace(
        get=lambda: SimpleNamespace(exists=True, to_dict=lambda: {'completed': False}),
        update=lambda values: saved.update(values),
    )
    owner = SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda task_id: document))
    monkeypatch.setattr(
        tasks, 'db', SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda uid: owner))
    )
    monkeypatch.setattr(tasks, 'bump_action_items_list_version', lambda uid: None)
    monkeypatch.setattr(tasks, '_record_followup_completion', lambda uid, task_id: events.append(saved['completed']))
    assert tasks.mark_action_item_completed('u', 'a', True)
    assert events == [True]


def test_mentor_reply_can_prove_exposure_when_push_was_denied(store, monkeypatch):
    item = ready(store, producer='conversation_mentor_v2')
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    ledger.record_mentor_chat(
        uid='u',
        item_id=item['item_id'],
        claim_token=item['claim_token'],
        status='persisted',
        message_id='chat-message',
        firestore_client=store,
        now=NOW,
    )
    monkeypatch.setattr(mapping, 'utc_now', lambda: NOW + timedelta(minutes=2))
    monkeypatch.setattr(mapping, 'recent_mentor_query', lambda *args: query_for(store, item))
    mapping.record_mentor_reply('u', firestore_client=store)
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    assert row['delivered'] and row['acted_24h']


def test_server_reducer_refuses_reply_without_persisted_chat_or_exposure(store):
    import pytest
    from config.proactivity_v2 import ProactivityDenied

    item = ready(store, producer='conversation_mentor_v2')
    with pytest.raises(ProactivityDenied, match='chat_unconfirmed'):
        ledger.record_server_outcome(item['item_id'], 'replied', uid='u', firestore_client=store, now=NOW)


@pytest.mark.parametrize(
    'anchor',
    [NOW.replace(tzinfo=None), NOW, NOW.isoformat(), NOW.isoformat().replace('+00:00', 'Z'), NOW.timestamp()],
)
@pytest.mark.parametrize('already_delivered', [True, False])
def test_mixed_mentor_anchors_reach_the_real_outcome_reducer(store, monkeypatch, anchor, already_delivered):
    item = ready(store, producer='conversation_mentor_v2')
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    row.update(mentor_chat_message_id='chat-message', mentor_chat_persisted_at=anchor)
    if already_delivered:
        row.update(delivered=True, delivered_at=anchor)
    monkeypatch.setattr(mapping, 'utc_now', lambda: NOW + timedelta(minutes=2))
    monkeypatch.setattr(mapping, 'recent_mentor_query', lambda *args: query_for(store, item))

    mapping.record_mentor_reply('u', firestore_client=store)
    mapping.record_mentor_reply('u', firestore_client=store)

    saved = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    assert saved['acted_24h'] and saved['delivered']
    assert list(saved['outcomes']) == ['replied']


@pytest.mark.parametrize(
    'anchor',
    [None, 'bad', True, float('nan'), 10**100, NOW + timedelta(days=1), datetime.max.replace(tzinfo=timezone.utc)],
)
def test_bad_or_future_mentor_anchor_does_not_abort_later_records(store, monkeypatch, anchor):
    item = ready(store, producer='conversation_mentor_v2')
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    row.update(mentor_chat_message_id='chat-message', mentor_chat_persisted_at=NOW)
    bad = dict(row, delivered_at=anchor, mentor_chat_persisted_at=anchor)
    missing_id = {key: value for key, value in row.items() if key != 'item_id'}
    monkeypatch.setattr(mapping, 'utc_now', lambda: NOW + timedelta(minutes=2))
    monkeypatch.setattr(
        mapping,
        'recent_mentor_query',
        lambda *args: SimpleNamespace(
            stream=lambda: [
                SimpleNamespace(to_dict=lambda: bad),
                SimpleNamespace(to_dict=lambda: missing_id),
                SimpleNamespace(to_dict=lambda: row),
            ]
        ),
    )

    mapping.record_mentor_reply('u', firestore_client=store)

    assert store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]['acted_24h']


def test_task_completion_skips_missing_item_id_and_still_credits_valid_item(store, monkeypatch):
    item = ready(store)
    outcome(store, item, 'shown')
    row = store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]
    missing_id = {key: value for key, value in row.items() if key != 'item_id'}
    monkeypatch.setattr(mapping, 'utc_now', lambda: NOW + timedelta(minutes=2))
    monkeypatch.setattr(
        mapping,
        'task_items_query',
        lambda *args: SimpleNamespace(
            stream=lambda: [SimpleNamespace(to_dict=lambda: missing_id), SimpleNamespace(to_dict=lambda: row)]
        ),
    )

    mapping.record_task_completion('u', 'a', firestore_client=store)

    assert store.rows[('users', 'u', ledger.ITEMS, item['item_id'])]['acted_24h']
