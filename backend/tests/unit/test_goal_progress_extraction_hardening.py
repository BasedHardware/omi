"""Goal progress extraction: accept clear replies, keep applied writes, and refuse stale decreases."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import routers.goals as goals_router
import utils.conversations.process_conversation as processing
import utils.llm.goals as goals_llm
from database.conversation_effect_fence import ConversationEffectFenced

UPDATED_AT = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)


@pytest.fixture
def extract(monkeypatch):
    """Run an extraction against a fixed model reply. ``env.write`` records the goal writes."""
    env = SimpleNamespace(
        goals=[
            {'id': key, 'title': key, 'current_value': 10.0, 'target_value': 100.0, 'updated_at': UPDATED_AT}
            for key in ('g1', 'g2', 'g3')
        ],
        write=MagicMock(),
        prompts=[],
    )
    monkeypatch.setattr(goals_llm, 'generated_compute_allowed', lambda *_a, **_k: True)
    monkeypatch.setattr(goals_llm.goals_db, 'get_user_goals', lambda *_a, **_k: env.goals)
    monkeypatch.setattr(goals_llm.goals_db, 'update_goal_progress', env.write)

    def run(reply, text='I have read twelve books', **kwargs):
        content = reply if isinstance(reply, str) or (reply and 'type' in reply[0]) else json.dumps(reply)

        def invoke(prompt):
            env.prompts.append(prompt)
            return SimpleNamespace(content=content)

        monkeypatch.setattr(goals_llm, 'get_llm', lambda *_a, **_k: SimpleNamespace(invoke=invoke))
        return goals_llm.extract_and_update_goal_progress('u1', text, **kwargs)

    env.run = run
    return env


def test_found_may_be_omitted(extract):
    result = extract.run([{'goal_id': 'g1', 'value': 12}])
    assert result['status'] == 'updated' and 'truncated' not in result
    extract.write.assert_called_once_with('u1', 'g1', 12.0)


@pytest.mark.parametrize(
    'item', [{'found': False, 'value': 12}, {'value': None}, {'value': -1}, {'value': 'many'}, {'value': True}]
)
def test_unusable_items_are_skipped(extract, item):
    assert extract.run([{'goal_id': 'g1', **item}])['status'] == 'no_update'
    extract.write.assert_not_called()


def test_block_list_reply_is_read(extract):
    reply = json.dumps([{'goal_id': 'g1', 'value': 12}])
    result = extract.run([{'type': 'text', 'text': reply[:9]}, {'type': 'text', 'text': reply[9:]}])
    assert result['status'] == 'updated'


@pytest.mark.parametrize('length,truncated', [(501, False), (8000, False), (8001, True)])
def test_long_text_keeps_its_end(extract, length, truncated):
    ending = 'total is 12'
    text = 'S' + 'x' * (length - 1 - len(ending)) + ending
    for reply in ([{'goal_id': 'g1', 'value': 12}], []):
        assert extract.run(reply, text=text).get('truncated', False) is truncated
    assert f'{ending}"' in extract.prompts[0]
    assert ('"Sxx' in extract.prompts[0]) is not truncated


THREE = [{'goal_id': key, 'value': 12} for key in ('g1', 'g2', 'g3')]


def test_later_failure_reports_the_applied_writes(extract):
    extract.write.side_effect = [None, RuntimeError('private words'), None]
    result = extract.run(THREE)
    assert result['status'] == 'partial' and result['message'] == 'RuntimeError'
    assert [update['goal_id'] for update in result['updates']] == ['g1']


def test_one_refused_goal_does_not_stop_the_others(extract):
    extract.write.side_effect = [None, ValueError, None]
    result = extract.run(THREE)
    assert result['status'] == 'partial'
    assert [update['goal_id'] for update in result['updates']] == ['g1', 'g3']


def test_first_failure_is_an_error(extract):
    extract.write.side_effect = RuntimeError
    assert extract.run(THREE)['status'] == 'error'


def test_fence_still_raises_after_a_write(extract):
    extract.write.side_effect = [None, ConversationEffectFenced()]
    with pytest.raises(ConversationEffectFenced):
        extract.run(THREE)


@pytest.mark.parametrize(
    'value,kwargs,written',
    [
        (5, {}, True),
        (5, {'allow_decrease': False}, False),
        (5, {'allow_decrease': False, 'source_time': UPDATED_AT - timedelta(hours=1)}, False),
        (5, {'allow_decrease': False, 'source_time': UPDATED_AT}, False),
        (5, {'allow_decrease': False, 'source_time': UPDATED_AT + timedelta(hours=1)}, True),
        (5, {'allow_decrease': False, 'source_time': datetime(2026, 5, 1, 13)}, True),
        (12, {'allow_decrease': False, 'source_time': UPDATED_AT - timedelta(hours=1)}, True),
    ],
)
@pytest.mark.parametrize('updated_at', [UPDATED_AT, UPDATED_AT.isoformat(), '2026-05-01T12:00:00Z'])
def test_decrease_needs_a_newer_source(extract, value, kwargs, written, updated_at):
    extract.goals[0]['updated_at'] = updated_at
    extract.run([{'goal_id': 'g1', 'value': value}], **kwargs)
    assert extract.write.called is written


@pytest.mark.parametrize('updated_at', [None, 'yesterday'])
def test_decrease_is_refused_when_the_goal_has_no_readable_time(extract, updated_at):
    extract.goals[0]['updated_at'] = updated_at
    extract.run([{'goal_id': 'g1', 'value': 5}], allow_decrease=False, source_time=UPDATED_AT)
    extract.write.assert_not_called()


def test_route_returns_partial_updates(monkeypatch):
    update = {'goal_id': 'g1', 'goal_title': 'Books', 'old_value': 10.0, 'new_value': 12.0, 'reasoning': ''}
    partial = {'status': 'partial', 'updates': [update], 'message': 'RuntimeError', 'truncated': True}
    monkeypatch.setattr(goals_router, 'require_generated_compute', lambda *_a, **_k: None)
    monkeypatch.setattr(goals_router, 'enforce_chat_quota', lambda *_a, **_k: None)
    monkeypatch.setattr(goals_router, 'extract_and_update_goal_progress', lambda *_a: partial)
    payload = goals_router.extract_and_update_progress(goals_router.ProgressExtractRequest(text='t'), uid='u1')
    response = goals_router.ProgressExtractResponse.model_validate(payload)
    assert response.updated is True
    assert (response.updates[0].goal_id, response.updates[0].new_value) == ('g1', 12.0)


def test_conversation_progress_carries_its_source_time_and_releases_lock_on_partial(monkeypatch):
    calls = MagicMock(return_value={'status': 'updated', 'updates': []})
    released = []
    monkeypatch.setattr(processing, 'extract_and_update_goal_progress', calls)
    monkeypatch.setattr(processing, 'is_pre_pairing_quarantined', lambda _c: False)
    monkeypatch.setattr(processing, 'skip_goal_call', lambda _c: False)
    monkeypatch.setattr(processing, 'goals_background_llm_enabled', lambda: True)
    monkeypatch.setattr(processing.redis_db, 'try_acquire_conversation_goal_lock', lambda *_: True)
    monkeypatch.setattr(processing.redis_db, 'release_conversation_goal_lock', lambda u, cid: released.append((u, cid)))
    finished = UPDATED_AT + timedelta(minutes=10)
    conversation = SimpleNamespace(
        id='c1',
        started_at=UPDATED_AT,
        finished_at=finished,
        structured=SimpleNamespace(overview='Read twelve books so far'),
    )
    assert processing.update_goal_progress('u1', conversation) is True
    assert calls.call_args.kwargs['allow_decrease'] is False
    assert calls.call_args.kwargs['source_time'] == finished
    assert released == []

    calls.return_value = {'status': 'partial', 'updates': [{'goal_id': 'g1'}], 'message': 'RuntimeError'}
    assert processing.update_goal_progress('u1', conversation) is False
    assert released == [('u1', 'c1')]


def test_transactional_decrease_guard_rejects_stale_concurrent_write_and_uses_progress_source_at(monkeypatch):
    import database.goals as goals_db
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    goal_doc = ('users', 'u1', 'goals', 'g1')
    older_source = datetime(2026, 5, 1, 9, 0, tzinfo=timezone.utc)
    newer_source = datetime(2026, 5, 1, 9, 10, tzinfo=timezone.utc)
    store = StrictFirestore(
        {
            goal_doc: {
                'id': 'g1',
                'title': 'Books',
                'goal_type': 'numeric',
                'current_value': 10.0,
                'target_value': 100.0,
                'is_active': True,
                'created_at': older_source,
                'updated_at': datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc),
                'progress_source_at': older_source,
            }
        }
    )
    monkeypatch.setattr(goals_db, '_history_date_str', lambda *_a, **_k: '2026-05-01')

    # Newer conversation finished before write wall-clock updated_at (12:00) but after progress_source_at (09:00): allowed.
    updated = goals_db.update_goal_progress(
        'u1', 'g1', 8.0, firestore_client=store, allow_decrease=False, source_time=newer_source
    )
    assert updated is not None and store.rows[goal_doc]['current_value'] == 8.0
    assert store.rows[goal_doc]['progress_source_at'] == newer_source

    # Stale concurrent worker with older source_time is rejected atomically inside the transaction.
    refused = goals_db.update_goal_progress(
        'u1', 'g1', 5.0, firestore_client=store, allow_decrease=False, source_time=older_source
    )
    assert refused is None
    assert store.rows[goal_doc]['current_value'] == 8.0
