from contextlib import nullcontext
import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database.support_actions import ActionContext, ActionRecord
from utils.support import recovery as r

NOW = datetime(2026, 12, 27, tzinfo=timezone.utc)
CTX = ActionContext('OPS-1', 'test', 'retry', 'operator', principal='verified')


@pytest.mark.parametrize(
    'changed',
    [
        {'ticket': 'other'},
        {'principal': 'other'},
        {'actor': 'other'},
        {'agent': 'other'},
        {'command': 'other'},
        {'outcome': 'failed'},
        {'apply': True},
        {'consumed_by': 'used'},
        {'before_digest': 'changed'},
        {'finished_at': NOW - timedelta(minutes=11)},
        {'finished_at': NOW + timedelta(minutes=1)},
    ],
)
def test_preview_binding(changed):
    row = dict(
        ticket='OPS-1',
        principal='verified',
        actor='test',
        agent='operator',
        command='recovery retry',
        outcome='succeeded',
        before_digest='preview',
        apply=False,
        finished_at=NOW,
    )
    r._check_preview(row, CTX, 'recovery retry', 'preview', NOW)
    with pytest.raises(r.Refused):
        r._check_preview({**row, **changed}, CTX, 'recovery retry', 'preview', NOW)


@pytest.mark.parametrize('uid', ['a/b', '', '..', '*', 'a b', 'a' * 129])
def test_one_identifier(uid):
    with pytest.raises(r.Refused):
        r._id(uid)


@pytest.mark.parametrize(
    'change',
    [
        {'automatic': True},
        {'automatic': None},
        {'token': None},
        {'trial_grant': True},
        {'pending_upgrade': {'trial': 1}},
        {'intake_wait': {'wait': True}},
    ],
)
def test_no_new_choice(monkeypatch, change):
    ref = Mock()
    ref.get.return_value.to_dict.return_value = {'token': 'id', 'automatic': False, **change}
    monkeypatch.setattr(r.processing_backlog, 'summary_ref', lambda *a, **kw: ref)
    monkeypatch.setattr(r, 'is_active', lambda row: True)
    with pytest.raises(r.Refused):
        r._retry(Mock(), 'one')


def test_retry_is_dry_first(monkeypatch):
    run = AsyncMock(return_value=False)
    consume = Mock()
    monkeypatch.setattr(r, '_guard', Mock())
    monkeypatch.setattr(r, '_consume', consume)
    monkeypatch.setattr(r, 'account_deletion_firestore_client', Mock())
    monkeypatch.setattr(r, '_retry', lambda *a: {'token': 'token'})
    monkeypatch.setattr(r.processing_backlog_worker, 'run', run)
    args = SimpleNamespace(action='retry', uid='one', preview=None)
    record = ActionRecord('first')
    assert not r.recover(args, CTX, record)['attempted']
    assert record.before_digest
    run.assert_not_called()
    consume.assert_not_called()
    args.preview = 'first'
    apply = ActionContext('OPS-1', 'test', 'retry', 'operator', apply=True, principal='verified')
    assert r.recover(args, apply, ActionRecord('second'))['attempted']
    run.assert_awaited_once_with('one', expected_choice='token', max_items=1)
    consume.assert_called_once()


PRIVATE = {
    'visibility': 'private',
    'status': 'completed',
    'discarded': True,
    'relevance_decision': {'decided_by': 'jev', 'verdict': 'discard'},
}


@pytest.mark.parametrize(
    'changed',
    [
        {'visibility': 'public'},
        {'deleted': True},
        {'deleted_at': 1},
        {'recording': True},
        {'home_hidden': True},
        {'is_locked': True},
        {'record_lane_owner': 'batch_live_v1'},
        {'pre_pairing_quarantined': True},
        {'relevance_decision': {}},
        {'discarded': False},
        {'shared_with': ['x']},
    ],
)
def test_restore_only_private_auto_discard(changed):
    assert r._can_restore(PRIVATE)
    assert not r._can_restore({**PRIVATE, **changed})


def test_consent_and_tombstone():
    args = SimpleNamespace(uid='u', conversation='c', customer_consent=False)
    client = Mock()
    with pytest.raises(r.Refused, match='consent'):
        r._restore(client, args, CTX, ActionRecord('first'))
    client.collection.assert_not_called()
    args.customer_consent = True
    with pytest.raises(r.Refused, match='eligible'):
        r._restore(client, args, CTX, ActionRecord('first'))


def test_storage_bound_to_one_held_generation():

    digest = hashlib.sha256(b'user').hexdigest()
    path = f'batch-pipeline/batch_pipeline_prod/owners/{digest}/audio/piece/' + 'a' * 32 + '.enc'
    job = dict(owner_id='user', segment_id='piece', state='allowance_held', audio_uri='gs://stage/' + path + '#57')

    def ref(**change):
        return r.audio_protection._reference('user', 'piece', {**job, **change}, 'batch_pipeline_prod', 'stage')

    assert ref() == (path, 57)
    for change in [
        dict(owner_id='other'),
        dict(state='done'),
        dict(audio_erased_at=1),
        dict(owner_cancelled=True),
        dict(audio_uri='gs://stage/' + path),
        dict(audio_uri='gs://other/' + path + '#57'),
        dict(audio_uri='gs://stage/' + path.replace('piece', 'other') + '#57'),
    ]:
        assert ref(**change) is None


def test_storage_apply_refused(monkeypatch):
    monkeypatch.setattr(r, 'account_deletion_firestore_client', Mock())
    monkeypatch.setattr(r, '_guard', Mock())
    args = SimpleNamespace(action='storage', uid='one', operation='remove', segment='test')
    with pytest.raises(r.Refused, match='preview only'):
        r.recover(args, ActionContext('OPS-1', 'test', 'inspect', 'operator', apply=True), ActionRecord('x'))


@pytest.mark.parametrize('case', ['deletion', 'legal', 'active'])
def test_protected_accounts(monkeypatch, case):

    monkeypatch.setattr(r.legal_holds, 'external_write_fence', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(r.legal_holds, 'read_legal_hold', lambda *a, **kw: {'active': case == 'legal'})
    client = Mock()
    client.collection.return_value.document.return_value.get.return_value.exists = case == 'deletion'
    if case == 'active':
        r._guard(client, 'one')
    else:
        with pytest.raises(r.Refused):
            r._guard(client, 'one')


def test_restore_aborts_if_changed_during_review(monkeypatch):
    client = Mock()
    account = client.collection.return_value.document.return_value
    marker, ref = Mock(), Mock()
    account.collection.side_effect = [Mock(document=Mock(return_value=marker)), Mock(document=Mock(return_value=ref))]
    marker.get.return_value.exists = False
    ref.get.return_value = Mock(update_time=NOW, to_dict=lambda: PRIVATE)
    monkeypatch.setattr(r, '_guard', Mock())
    monkeypatch.setattr(r, '_consume', Mock())

    def race(uid, cid, *, guard):
        guard(Mock(), Mock(update_time=NOW + timedelta(seconds=1)))
        pytest.fail('unexpected restore')

    monkeypatch.setattr(r.conversations, 'restore_conversation_from_discarded', race)
    args = SimpleNamespace(action='restore', uid='one', conversation='cid', customer_consent=True)
    with pytest.raises(r.Refused, match='changed'):
        r._restore(client, args, ActionContext('OPS-1', 'test', 'restore', 'operator', apply=True), ActionRecord('x'))
