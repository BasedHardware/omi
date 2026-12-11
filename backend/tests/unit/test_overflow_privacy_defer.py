"""#27881: a privacy-blocked overflow-stamped ready row leaves the overflow pump's scan through an
overflow_due_at-only, fence-exempt update (the record drainer's privacy defer contract)."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.jobstore.postgres_store import PostgresStore
from testing.pipeline_sim.store import CustomerData, SimStore
from utils.batch_pipeline.provider_stt_admission import OVERFLOW_DUE_FIELD


class Snap:
    def __init__(self, doc):
        self._doc, self.exists = doc, doc is not None

    def to_dict(self):
        return self._doc


class Client:
    def __init__(self, doc):
        self.doc = doc
        self.tx = SimpleNamespace(update=Mock(), set=Mock(), create=Mock(), delete=Mock())

    def collection(self, name):
        assert name == 'batch_pipeline_dev_jobs'
        return SimpleNamespace(document=lambda key: SimpleNamespace(get=lambda transaction=None: Snap(self.doc)))

    def transaction(self, **options):
        return self.tx


@pytest.fixture
def recovery(monkeypatch):
    from google.cloud import firestore
    from database import batch_pipeline_recovery as recovery

    monkeypatch.setattr(firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(recovery, 'mirror_refresh', lambda *_: None)
    monkeypatch.setattr(
        recovery, 'assert_batch_write_allowed', Mock(side_effect=BatchPrivacyBlocked('account_deleted'))
    )
    return recovery


def stamped(**fields):
    return {
        'state': 'ready',
        'compute_decision': {'outcome': 'unattempted'},
        'overflow_language': 'en',
        'overflow_due_at': 5.0,
        'owner_id': 'u',
        'conversation_id': 'c',
        'privacy_generation': 0,
        **fields,
    }


NOT_DUE = [
    stamped(state='leased'),
    stamped(state='provider_pending'),
    stamped(state='record_pending'),
    stamped(compute_decision={'outcome': 'admitted'}),
    stamped(compute_decision=None),
    stamped(overflow_due_at=50.0),  # not due yet: the scan does not read it
    stamped(overflow_due_at=True),
    {key: value for key, value in stamped().items() if key != 'overflow_due_at'},
]


def test_the_defer_field_is_the_pump_scan_field(recovery):
    assert recovery.OVERFLOW_DEFER_FIELD == OVERFLOW_DUE_FIELD
    assert recovery.PRIVACY_DEFER_FIELDS == frozenset({'available_at', OVERFLOW_DUE_FIELD})


def test_blocked_row_gets_an_update_of_overflow_due_at_only(recovery):
    client = Client(stamped())
    assert recovery.defer_privacy_blocked_overflow(client, 'batch_pipeline_dev', 'j', 910.0, 10.0) is True
    client.tx.update.assert_called_once()
    assert client.tx.update.call_args.args[1] == {'overflow_due_at': 910.0}
    # An UPDATE (exists precondition), never a set/create that could recreate a purged job.
    client.tx.set.assert_not_called()
    client.tx.create.assert_not_called()
    client.tx.delete.assert_not_called()


def test_purged_job_is_not_resurrected(recovery):
    client = Client(None)
    assert recovery.defer_privacy_blocked_overflow(client, 'batch_pipeline_dev', 'j', 910.0, 10.0) is False
    client.tx.update.assert_not_called()
    client.tx.set.assert_not_called()
    client.tx.create.assert_not_called()


@pytest.mark.parametrize('doc', NOT_DUE)
def test_only_a_due_ready_unattempted_stamped_row_moves(recovery, doc):
    client = Client(doc)
    assert recovery.defer_privacy_blocked_overflow(client, 'batch_pipeline_dev', 'j', 910.0, 10.0) is False
    client.tx.update.assert_not_called()
    recovery.assert_batch_write_allowed.assert_not_called()


def test_an_allowed_row_is_left_to_the_pump(recovery, monkeypatch):
    monkeypatch.setattr(recovery, 'assert_batch_write_allowed', Mock(return_value=3))
    client = Client(stamped())
    assert recovery.defer_privacy_blocked_overflow(client, 'batch_pipeline_dev', 'j', 910.0, 10.0) is False
    client.tx.update.assert_not_called()


def test_the_fence_is_rechecked_for_the_rows_own_owner_and_generation(recovery):
    client = Client(stamped(privacy_generation=7))
    recovery.defer_privacy_blocked_overflow(client, 'batch_pipeline_dev', 'j', 910.0, 10.0)
    args, kwargs = recovery.assert_batch_write_allowed.call_args
    assert args[2] == 'u' and kwargs == {'conversation_ids': ('c',), 'expected_generation': 7}


def test_any_other_field_in_the_defer_write_is_refused(recovery, monkeypatch):
    original = recovery.overflow_privacy_defer_update

    def widened(until):
        return {**original(until), 'state': 'ready'}

    monkeypatch.setattr(recovery, 'overflow_privacy_defer_update', widened)
    client = Client(stamped())
    with pytest.raises(ValueError, match='overflow_due_at only'):
        recovery.defer_privacy_blocked_overflow(client, 'batch_pipeline_dev', 'j', 910.0, 10.0)
    client.tx.update.assert_not_called()


@pytest.mark.parametrize(
    'update,field',
    [
        ({}, 'overflow_due_at'),
        ({'available_at': 1.0}, 'overflow_due_at'),  # one defer never writes the other's field
        ({'overflow_due_at': 1.0}, 'available_at'),
        ({'overflow_due_at': 1.0, 'overflow_language': None}, 'overflow_due_at'),
        ({'state': 'privacy_blocked'}, 'state'),  # a field outside the list fails closed
    ],
)
def test_the_field_check_fails_closed(recovery, update, field):
    with pytest.raises(ValueError):
        recovery._check_privacy_defer_fields(update, field)


# -- Postgres and the simulator keep the same contract ------------------------------------------------


def postgres(doc, *, blocked=True):
    tx = SimpleNamespace(
        conn=object(),
        get=lambda table, key: dict(doc) if doc else {},
        check_privacy=Mock(side_effect=BatchPrivacyBlocked('account_deleted') if blocked else None),
        store=SimpleNamespace(write_doc=Mock()),
        put=Mock(),
    )
    store = object.__new__(PostgresStore)
    store.run = lambda body: body(tx)
    return store, tx


def test_postgres_writes_overflow_due_at_only_on_a_blocked_due_row():
    store, tx = postgres(stamped())
    assert store.defer_privacy_blocked_overflow('j', 910.0, 10.0) is True
    _, table, key, written = tx.store.write_doc.call_args.args
    assert (table, key, written) == ('jobs', 'j', {**stamped(), 'overflow_due_at': 910.0})
    tx.put.assert_not_called()  # not a put: the flush fence never runs on it


@pytest.mark.parametrize('doc', [None, *NOT_DUE])
def test_postgres_leaves_missing_and_not_due_rows(doc):
    store, tx = postgres(doc)
    assert store.defer_privacy_blocked_overflow('j', 910.0, 10.0) is False
    tx.store.write_doc.assert_not_called()


def test_postgres_leaves_an_allowed_row():
    store, tx = postgres(stamped(), blocked=False)
    assert store.defer_privacy_blocked_overflow('j', 910.0, 10.0) is False
    tx.store.write_doc.assert_not_called()


def test_the_simulator_models_the_same_write():
    customer = CustomerData()
    customer.add_user('u')
    customer.add_conversation('u', 'c')
    store = SimStore(customer)
    store.apply(('jobs', 'j'), stamped())
    assert store.defer_privacy_blocked_overflow('j', 910.0, 10.0) is False  # not blocked
    customer.block_privacy('u')
    assert store.defer_privacy_blocked_overflow('j', 910.0, 10.0) is True
    assert store.rows[('jobs', 'j')] == {**stamped(), 'overflow_due_at': 910.0}
    assert store.defer_privacy_blocked_overflow('missing', 910.0, 10.0) is False
    assert ('jobs', 'missing') not in store.rows
