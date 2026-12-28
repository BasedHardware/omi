"""quarantine_fenced: a fenced unit becomes terminal privacy_blocked and leaves the owner's merge.

Regression (2026-12-03): GPU leased/retry units fenced by privacy kept merge_pending=True. OrderedMerge never
skips a privacy_blocked head, so each such head held every later capture of its owner, fresh ones included, for
weeks (1,167 heads across 65 owners, 9-28 days old).
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import batch_pipeline_recovery as recovery
from database.batch_pipeline_policy import unit_privacy_ids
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
    fenced = Mock(side_effect=BatchPrivacyBlocked('account_deleted'))
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', fenced)
    client = _Client({'state': state, 'owner_id': 'u', 'merge_pending': True, 'token': 't', 'lease_until': 9.0})
    assert recovery.quarantine_fenced(client, 'batch_pipeline_dev', 'j', 5.0) is True
    (reference, update), _ = client.tx.update.call_args
    assert reference is client.ref
    assert update == {
        'state': 'privacy_blocked',
        'token': '',
        'lease_until': 0.0,
        'privacy_blocked_at': 5.0,
        # What a restored account restarts by (utils/batch_pipeline/deletion_restart.py).
        'privacy_blocked_reason': 'account_deleted',
        'merge_pending': False,
    }


def test_the_revoke_checks_the_same_identities_as_the_lease(monkeypatch):
    """A deleted chunk identity refuses the lease. Rechecking fewer identities would ack a unit still in the merge."""
    from database.jobstore.postgres_store import PostgresStore

    job = {
        'state': 'provider_pending',
        'owner_id': 'u',
        'conversation_id': 'card',
        'capture_at': 10,
        'projection_binding': {'source': 'omi'},
    }
    identities = unit_privacy_ids(job)
    assert len(identities) == 2

    firestore = Mock(side_effect=BatchPrivacyBlocked('fenced'))
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', firestore)
    assert recovery.quarantine_fenced(_Client(job), 'batch_pipeline_dev', 'j', 5.0) is True
    assert firestore.call_args.kwargs['conversation_ids'] == identities

    tx = Mock(get=Mock(return_value=job), check_privacy=Mock(side_effect=BatchPrivacyBlocked('fenced')))
    assert PostgresStore.quarantine_fenced(SimpleNamespace(run=lambda revoke: revoke(tx)), 'j', 5.0) is True
    assert tx.check_privacy.call_args.args[1] == identities


@pytest.mark.parametrize('reason', ['redirect_cycle', 'redirect_missing', 'fence_budget', 'deleted'])
@pytest.mark.parametrize('state,vendor', [('provider_pending', True), ('provider_running', True), ('leased', False)])
def test_a_broken_link_never_ends_a_vendor_unit(monkeypatch, state, vendor, reason):
    """The refusal may change to a broken link between the caller's read and this recheck."""
    from database.jobstore.postgres_store import PostgresStore

    refusal = Mock(side_effect=BatchPrivacyBlocked(f'conversation_{reason}'))
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', refusal)
    job = {'state': state, 'owner_id': 'u', 'conversation_id': 'card', 'merge_pending': True}
    ended = reason == 'deleted' or not vendor
    client = _Client(job)
    assert recovery.quarantine_fenced(client, 'batch_pipeline_dev', 'j', 5.0) is ended
    assert client.tx.update.called is ended
    tx = Mock(get=Mock(return_value=job), check_privacy=refusal)
    assert PostgresStore.quarantine_fenced(SimpleNamespace(run=lambda revoke: revoke(tx)), 'j', 5.0) is ended
    assert tx.store.write_doc.called is ended
    if ended:
        assert tx.store.write_doc.call_args.args[-1]['privacy_blocked_reason'] == f'conversation_{reason}'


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
