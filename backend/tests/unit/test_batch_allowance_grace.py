"""One automatic grace credit per owner whose charge was declined, written at the owner check."""

from types import SimpleNamespace

import pytest

from config import allowance_grace as policy
from config.support_credit import FIELD
from utils import support_credit

# The grace imports utils.subscription lazily; load it at collection like the hold tests do.
from utils import subscription as subscription_utils
from utils.batch_pipeline import allowance_grace as grace
from utils.batch_pipeline import allowance_hold
from utils.batch_pipeline.allowance_hold import AllowanceHolds

NOW = 1_797_100_000.0


@pytest.fixture
def world(monkeypatch):
    monkeypatch.delenv(policy.ENABLED_ENV, raising=False)
    monkeypatch.delenv('SUPPORT_TRANSCRIPTION_CREDIT_ENABLED', raising=False)
    state = SimpleNamespace(account={}, spent=(18_400, 18_000), declined=True, writes=[], written=True)
    monkeypatch.setattr(grace.grace_db, 'read_account', lambda uid: state.account)
    monkeypatch.setattr(grace, '_spent', lambda uid: state.spent)
    monkeypatch.setattr(grace, '_charge_declined', lambda uid: state.declined)

    def write(uid, grant_id, entry):
        state.writes.append((uid, grant_id, entry))
        return state.written

    monkeypatch.setattr(grace.grace_db, 'write_grant', write)
    return state


def owner(held=40):
    return {'owner_id': 'synthetic-owner', 'held_count': held}


def test_owner_with_a_declined_charge_gets_one_two_day_grant(world):
    assert grace.AutoGrace(clock=lambda: NOW).offer(owner(), NOW) is True
    ((uid, grant_id, entry),) = world.writes
    assert (uid, grant_id) == ('synthetic-owner', policy.GRANT_ID)
    assert entry == {
        'seconds': 2 * 24 * 3600,
        'granted_at': int(NOW),
        'expires_at': int(NOW) + 2 * 86400,
        'baseline_seconds': 18_400,
        'allowance_seconds': 18_000,
    }
    # The stored shape is a support credit admission already understands.
    (parsed,) = support_credit.parse_grants({grant_id: entry})
    assert parsed.seconds == policy.SECONDS


@pytest.mark.parametrize(
    'account', [None, {FIELD: {policy.GRANT_ID: {'seconds': 1}}}, {FIELD: {'support-1': {'seconds': 1}}}]
)
def test_missing_or_already_credited_accounts_are_not_offered(world, account):
    world.account = account
    assert grace.AutoGrace(clock=lambda: NOW).offer(owner(), NOW) is False
    assert world.writes == []


def test_paid_owner_or_one_with_minutes_left_is_not_offered(world):
    world.spent = None
    assert grace.AutoGrace().offer(owner(), NOW) is False
    assert world.writes == []


@pytest.mark.parametrize('env', [policy.ENABLED_ENV, 'SUPPORT_TRANSCRIPTION_CREDIT_ENABLED'])
def test_either_switch_off_writes_nothing(world, monkeypatch, env):
    monkeypatch.setenv(env, 'off')
    assert grace.AutoGrace().offer(owner(), NOW) is False
    assert world.writes == []


def test_owner_without_parked_units_is_not_read(world, monkeypatch):
    monkeypatch.setattr(grace.grace_db, 'read_account', lambda uid: pytest.fail('read'))
    assert grace.AutoGrace().offer(owner(0), NOW) is False
    assert grace.AutoGrace().offer({'owner_id': 'synthetic-owner'}, NOW) is False


def test_parked_stock_is_released_at_the_hourly_limit_and_small_owners_never_wait(world):
    auto = grace.AutoGrace(grace.Budget(per_hour=3600), clock=lambda: NOW)
    assert auto.offer(owner(1000), NOW) is True
    # 1000 units of debt at one unit a second: the next large owner waits, a small one does not.
    assert auto.offer(owner(1000), NOW + 999) is False
    assert auto.offer(owner(policy.SMALL_UNITS), NOW + 999) is True
    assert auto.offer(owner(1000), NOW + 1000) is True
    assert len(world.writes) == 3


def test_one_owner_charges_the_limit_at_most_max_units(world):
    budget = grace.Budget(per_hour=3600)
    assert budget.take(10 * policy.MAX_UNITS, NOW)
    assert budget.debt == policy.MAX_UNITS


def test_refused_or_failed_write_returns_the_units(world):
    auto = grace.AutoGrace(grace.Budget(per_hour=3600), clock=lambda: NOW)
    world.written = False
    assert auto.offer(owner(1000), NOW) is False
    assert auto.budget.debt == 0

    def explode(uid, grant_id, entry):
        raise RuntimeError('firestore')

    grace.grace_db.write_grant = explode
    assert auto.offer(owner(1000), NOW) is False
    assert auto.budget.debt == 0


def test_spent_needs_a_valid_finite_plan_used_up_this_month(monkeypatch):
    plan = SimpleNamespace(plan='basic')
    monkeypatch.setattr(subscription_utils.users_db, 'get_user_valid_subscription', lambda uid, provision: plan)
    monkeypatch.setattr(subscription_utils, 'transcription_allowance_seconds', lambda value: 18_000)
    usage = {'transcription_seconds': 18_000}
    monkeypatch.setattr(subscription_utils, 'get_monthly_usage_for_subscription', lambda uid: usage)
    assert grace._spent('synthetic-owner') == (18_000, 18_000)
    # A paid or promoted plan in effect is never offered one, used up or not.
    plan.plan = SimpleNamespace(value='plus')
    assert grace._spent('synthetic-owner') is None
    plan.plan = SimpleNamespace(value='basic')
    assert grace._spent('synthetic-owner') == (18_000, 18_000)
    usage['transcription_seconds'] = 17_999
    assert grace._spent('synthetic-owner') is None
    usage['transcription_seconds'] = 'many'
    assert grace._spent('synthetic-owner') is None
    monkeypatch.setattr(subscription_utils, 'transcription_allowance_seconds', lambda value: None)
    assert grace._spent('synthetic-owner') is None
    monkeypatch.setattr(subscription_utils.users_db, 'get_user_valid_subscription', lambda uid, provision: None)
    assert grace._spent('synthetic-owner') is None


def test_owner_check_offers_the_grace_before_reading_entitlement(monkeypatch):
    monkeypatch.setattr(allowance_hold, 'enabled', lambda: True)
    order = []
    row = {'owner_id': 'synthetic-owner', 'active': True, 'held_count': 3, 'check_at': 0, 'revision': 1}

    class Store:
        def run(self, body):
            return body(SimpleNamespace(get=lambda table, key: row, put=lambda table, key, value: row.update(value)))

        def allowance_page(self, *args, **kwargs):
            return []

    def offered(owner, now):
        order.append(('grace', owner['held_count']))

    def entitled(uid, now, previous):
        order.append(('entitlement', uid))
        return 'generation', False

    AllowanceHolds(Store(), entitled, grace=offered)._owner('owner-key', NOW, 100)
    assert order == [('grace', 3), ('entitlement', 'synthetic-owner')]


def test_grant_write_refuses_a_deleting_or_already_credited_account(monkeypatch):
    from database import allowance_grace as grace_db

    stored = {'exists': True, 'data': {}}
    updates, owed = [], []

    class Ref:
        def get(self, fields, transaction=None):
            return SimpleNamespace(exists=stored['exists'], to_dict=lambda: dict(stored['data']))

    class Transaction:
        def update(self, ref, values):
            updates.append(values)

        def set(self, ref, values):
            owed.append(values['uid'])

    # The real decorator drives a live transaction; the body is what is under test.
    monkeypatch.setattr(grace_db.firestore, 'transactional', lambda body: body)
    client = SimpleNamespace(
        collection=lambda name: SimpleNamespace(document=lambda uid: Ref()),
        transaction=lambda max_attempts: Transaction(),
    )
    deleting = {'exists': False}
    monkeypatch.setattr(
        grace_db,
        'account_deletion_document',
        lambda uid, firestore_client: SimpleNamespace(get=lambda: SimpleNamespace(exists=deleting['exists'])),
    )
    entry = {'seconds': 1}
    assert grace_db.write_grant('synthetic-owner', 'auto_grace', entry, firestore_client=client) is True
    assert updates == [{FIELD: {'auto_grace': entry}}]
    stored['data'] = {FIELD: {'auto_grace': entry}}
    assert grace_db.write_grant('synthetic-owner', 'auto_grace', entry, firestore_client=client) is False
    stored.update(exists=False, data={})
    assert grace_db.write_grant('synthetic-owner', 'auto_grace', entry, firestore_client=client) is False
    stored['exists'], deleting['exists'] = True, True
    assert grace_db.write_grant('synthetic-owner', 'auto_grace', entry, firestore_client=client) is False
    assert len(updates) == 1
    assert owed == ['synthetic-owner']  # the grant asks for the owner's held audio in the same transaction


def test_a_free_owner_without_a_declined_charge_gets_no_grace(world):
    world.declined = False
    auto = grace.AutoGrace(clock=lambda: NOW)
    assert auto.offer(owner(1000), NOW) is False
    assert world.writes == [] and auto.budget.debt == 0


def _stripe_world(monkeypatch, stored, subscription, invoice):
    from utils import billing_reads

    monkeypatch.setattr(subscription_utils.users_db, 'get_user_valid_subscription', lambda uid, provision: stored)
    reads = []

    def read(legacy, service, operation, object_id, **params):
        reads.append((service, object_id))
        return SimpleNamespace(to_dict=lambda: subscription if service == 'subscriptions' else invoice)

    monkeypatch.setattr(billing_reads, 'stripe_read', read)
    return reads


def test_charge_declined_is_the_home_row_rule_read_from_stripe(monkeypatch):
    from models.users import PlanType, Subscription
    from utils import billing_recovery

    stored = Subscription(plan=PlanType.basic, stripe_subscription_id='sub_1')
    subscription = {'id': 'sub_1', 'status': 'past_due', 'latest_invoice': 'in_1'}
    reads = _stripe_world(monkeypatch, stored, subscription, {'id': 'in_1'})
    seen = []
    monkeypatch.setattr(
        billing_recovery, 'payment_issue_from_stripe', lambda uid, sub, invoice: seen.append((sub, invoice)) or object()
    )
    assert grace._charge_declined('synthetic-owner') is True
    assert reads == [('subscriptions', 'sub_1'), ('invoices', 'in_1')]
    assert seen == [(subscription, {'id': 'in_1'})]
    monkeypatch.setattr(billing_recovery, 'payment_issue_from_stripe', lambda uid, sub, invoice: None)
    assert grace._charge_declined('synthetic-owner') is False


@pytest.mark.parametrize(
    'stored_id, status', [(None, 'past_due'), ('pi_1', 'past_due'), ('sub_1', 'canceled'), ('sub_1', 'active')]
)
def test_never_subscribed_cancelled_or_paying_owners_have_no_declined_charge(monkeypatch, stored_id, status):
    from models.users import PlanType, Subscription

    stored = Subscription(plan=PlanType.basic, stripe_subscription_id=stored_id)
    reads = _stripe_world(monkeypatch, stored, {'id': 'sub_1', 'status': status, 'latest_invoice': 'in_1'}, {})
    assert grace._charge_declined('synthetic-owner') is False
    assert ('invoices', 'in_1') not in reads
