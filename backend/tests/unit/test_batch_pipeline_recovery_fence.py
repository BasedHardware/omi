"""quarantine_fenced: a fenced unit becomes terminal privacy_blocked and leaves the owner's merge.

Regression (2026-12-03): GPU leased/retry units fenced by privacy kept merge_pending=True. OrderedMerge never
skips a privacy_blocked head and nothing resurrects one, so each such head held every later capture of its
owner, fresh ones included, for weeks (1,167 heads across 65 owners, 9-28 days old).
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import batch_pipeline_recovery as recovery
from database.batch_pipeline_privacy import BatchPrivacyBlocked


class _Snap:
    def __init__(self, doc):
        self._doc = doc

    def to_dict(self):
        return self._doc


class _Client:
    def __init__(self, job):
        self.job = job
        self.tx = SimpleNamespace(update=Mock())
        self.ref = SimpleNamespace(get=lambda transaction=None: _Snap(self.job))

    def collection(self, name):
        return SimpleNamespace(document=lambda key: self.ref)

    def transaction(self, **options):
        return self.tx


@pytest.fixture(autouse=True)
def plain_transactions(monkeypatch):
    from google.cloud import firestore

    monkeypatch.setattr(firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(recovery, 'mirror_refresh', lambda ns, keys: None)


@pytest.mark.parametrize(
    'state', ['leased', 'retry', 'allowance_held', 'provider_pending', 'provider_running', 'vendor_held']
)
def test_every_fenced_state_leaves_the_owner_merge(monkeypatch, state):
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', Mock(side_effect=BatchPrivacyBlocked('fenced')))
    client = _Client({'state': state, 'owner_id': 'u', 'merge_pending': True, 'token': 't', 'lease_until': 9.0})
    assert recovery.quarantine_fenced(client, 'batch_pipeline_dev', 'j', 5.0) is True
    (reference, update), _ = client.tx.update.call_args
    assert reference is client.ref
    assert update == {
        'state': 'privacy_blocked',
        'token': '',
        'lease_until': 0.0,
        'privacy_blocked_at': 5.0,
        'merge_pending': False,
    }


def test_an_unfenced_unit_is_not_written(monkeypatch):
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', Mock(return_value=1))
    client = _Client({'state': 'retry', 'owner_id': 'u', 'merge_pending': True})
    assert recovery.quarantine_fenced(client, 'batch_pipeline_dev', 'j', 5.0) is False
    client.tx.update.assert_not_called()


@pytest.mark.parametrize('state', ['ready', 'result_ready', 'committed', 'privacy_blocked'])
def test_states_outside_the_revocation_set_are_untouched(monkeypatch, state):
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', Mock(side_effect=BatchPrivacyBlocked('fenced')))
    client = _Client({'state': state, 'owner_id': 'u', 'merge_pending': True})
    assert recovery.quarantine_fenced(client, 'batch_pipeline_dev', 'j', 5.0) is False
    client.tx.update.assert_not_called()


def test_the_simulator_and_postgres_models_release_the_merge_too():
    # Parity guard: the three implementations must write the same terminal disposition.
    import inspect

    from database.jobstore import postgres_store
    from testing.pipeline_sim import store as sim_store

    for source in (inspect.getsource(postgres_store), inspect.getsource(sim_store)):
        body = source[source.index('def quarantine_fenced') :]
        body = body[: body.index('\n    def ', 1)]
        assert "'merge_pending': False" in body
        assert "if job['state'] in PROVIDER_STATES" not in body


# revoke_fenced_merge_head (#28578): a result_ready merge head refused by its own conversation's fence.


@pytest.mark.parametrize('reason', ['conversation_deleted', 'recording_privacy_changed'])
def test_a_conversation_fenced_result_head_leaves_the_owner_merge(monkeypatch, reason):
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', Mock(side_effect=BatchPrivacyBlocked(reason)))
    client = _Client(
        {'state': 'result_ready', 'owner_id': 'u', 'conversation_id': 'c', 'merge_pending': True, 'result': {}}
    )
    assert recovery.revoke_fenced_merge_head(client, 'batch_pipeline_dev', 'j', 5.0) is True
    (reference, update), _ = client.tx.update.call_args
    assert reference is client.ref
    assert update == {
        'state': 'privacy_blocked',
        'token': '',
        'lease_until': 0.0,
        'privacy_blocked_at': 5.0,
        'merge_pending': False,
    }


@pytest.mark.parametrize(
    'reason', ['account_deleted', 'privacy_generation_changed', 'data_protection_changed', 'conversation_fence_budget']
)
def test_an_owner_wide_or_structural_fence_keeps_the_result_head(monkeypatch, reason):
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', Mock(side_effect=BatchPrivacyBlocked(reason)))
    client = _Client({'state': 'result_ready', 'owner_id': 'u', 'conversation_id': 'c', 'merge_pending': True})
    assert recovery.revoke_fenced_merge_head(client, 'batch_pipeline_dev', 'j', 5.0) is False
    client.tx.update.assert_not_called()


def test_an_unfenced_result_head_is_not_written(monkeypatch):
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', Mock(return_value=1))
    client = _Client({'state': 'result_ready', 'owner_id': 'u', 'conversation_id': 'c', 'merge_pending': True})
    assert recovery.revoke_fenced_merge_head(client, 'batch_pipeline_dev', 'j', 5.0) is False
    client.tx.update.assert_not_called()


@pytest.mark.parametrize(
    'job',
    [
        {'state': 'result_ready', 'merge_pending': False},
        {'state': 'committed', 'merge_pending': False},
        {'state': 'retry', 'merge_pending': True},
        {'state': 'privacy_blocked', 'merge_pending': False},
        {},
    ],
)
def test_only_a_pending_result_head_can_be_retired(monkeypatch, job):
    monkeypatch.setattr(
        recovery, 'assert_batch_write_allowed', Mock(side_effect=BatchPrivacyBlocked('conversation_deleted'))
    )
    client = _Client({**job, 'owner_id': 'u', 'conversation_id': 'c'} if job else {})
    assert recovery.revoke_fenced_merge_head(client, 'batch_pipeline_dev', 'j', 5.0) is False
    client.tx.update.assert_not_called()


def test_the_result_head_recheck_includes_the_capture_source_conversation(monkeypatch):
    # The commit fence (batch_privacy_write_authority) checks both conversations; a head refused only
    # through its capture source must be rechecked through it too, or it would stall the owner again.
    fence = Mock(side_effect=BatchPrivacyBlocked('conversation_deleted'))
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', fence)
    client = _Client(
        {
            'state': 'result_ready',
            'owner_id': 'u',
            'conversation_id': 'c',
            'capture_source_conversation_id': 'src',
            'merge_pending': True,
        }
    )
    assert recovery.revoke_fenced_merge_head(client, 'batch_pipeline_dev', 'j', 5.0) is True
    assert fence.call_args.kwargs['conversation_ids'] == ('c', 'src')


def test_quarantine_keeps_its_own_conversation_recheck(monkeypatch):
    fence = Mock(return_value=1)
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', fence)
    client = _Client(
        {'state': 'retry', 'owner_id': 'u', 'conversation_id': 'c', 'capture_source_conversation_id': 'src'}
    )
    assert recovery.quarantine_fenced(client, 'batch_pipeline_dev', 'j', 5.0) is False
    assert fence.call_args.kwargs['conversation_ids'] == ('c',)
