"""Stripe renewal evidence, deadline, revocation, ordering and retry behavior on the real access reader."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import stripe
from fastapi import HTTPException
from google.api_core.exceptions import ServiceUnavailable

from config import stripe_renewal as policy
from config.refactor_modes import uid_digest
from database import owner_data_registry, stripe_checkout, stripe_renewal as receipts, users
from models.users import PlanType, Subscription
from tests.unit.fixtures.stripe_renewal import (
    CUSTOMER,
    END,
    MONTH,
    PRICE,
    PROOF,
    SID,
    SWITCH,
    UID,
    USER,
    effective,
    enroll,
    env,
    invoice,
    live,
    wake,
)
from utils import stripe_renewal as renewal, subscription
from utils.other.list_budget import ListReadBudget


def test_default_off_cohorts_kill_and_switch_failure(env, monkeypatch):
    rule = env.db.rows[SWITCH]
    rule.update(percent=0, qa_uid_sha256s=[uid_digest(UID)])
    assert receipts.enabled(UID) and not receipts.enabled('other')
    rule.update(percent=10, qa_uid_sha256s=[])
    assert 0 < sum(receipts.enabled(str(i)) for i in range(100)) < 100
    rule.update(percent=100)
    enroll(env)
    assert wake(env) and effective().plan == PlanType.plus
    for key, bad in [('disabled', True), ('enabled', False), ('percent', 50), ('percent', True)]:
        old = rule.get(key, False)
        rule[key] = bad
        assert effective().plan == PlanType.basic
        assert not wake(env, 120)
        rule[key] = old
    monkeypatch.setattr(stripe_checkout, 'rollout', Mock(side_effect=TimeoutError))
    assert effective().plan == PlanType.basic
    monkeypatch.delenv('STRIPE_RENEWAL_TASKS_HANDLER_URL')
    assert not receipts.enabled(UID)
    assert env.provider.call_count == 1


@pytest.mark.parametrize('delay_minutes', [5, 60])
def test_delayed_recheck_preserves_pro_without_moving_deadline(env, monkeypatch, delay_minutes):
    monkeypatch.delenv('STRIPE_PLUS_MONTHLY_PRICE_ID')
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', PRICE)
    env.user['subscription']['plan'] = 'unlimited_v2'
    enroll(env)
    assert wake(env)
    due = END + 120
    assert env.db.rows[PROOF]['due'] == due
    env.now = due + delay_minutes * 60
    # A read while the worker is stalled must work without refreshing the receipt.
    assert effective().plan == PlanType.unlimited_v2
    assert env.provider.call_count == 1
    assert asyncio.run(renewal.reconcile(UID, SID, END, due=due))
    assert env.provider.call_count == 2
    assert env.now < env.db.rows[PROOF]['due'] <= END + policy.CAP
    assert effective().plan == PlanType.unlimited_v2
    assert effective().current_period_end == END
    env.now = END + policy.CAP - 1
    assert effective().plan == PlanType.unlimited_v2
    env.now += 1
    assert effective().plan == PlanType.basic


def test_anchored_deadline_duplicate_wakes_and_operational_signal(env, caplog):
    enroll(env)
    env.now = END - 1
    assert not receipts.access(UID, Subscription(**env.user['subscription']))
    for offset in (0, *policy.OFFSETS[:-1]):
        assert wake(env, offset)
        assert wake(env, offset)
        assert effective().plan == PlanType.plus
    assert env.provider.call_count == len(policy.OFFSETS)
    assert set(t[0] for t in env.tasks.values()) == {END, *(END + t for t in policy.OFFSETS)}
    assert caplog.text.count('unconfirmed_24h') == 1
    assert all(s not in caplog.text for s in ('sensitive', UID, SID, CUSTOMER))
    env.now = END + policy.CAP - 1
    assert effective().plan == PlanType.plus
    for late in (0, 1, 3600):
        wake(env, policy.CAP + late)
        assert effective().plan == PlanType.basic
    assert env.provider.call_count == len(policy.OFFSETS)


@pytest.mark.parametrize(
    'error,allowed',
    [
        (stripe.APIConnectionError('lost'), True),
        (stripe.RateLimitError('busy', http_status=429), True),
        (stripe.APIError('down', http_status=503), True),
        (stripe.APIError('bad', http_status=400), False),
        (stripe.APIError('parse error', http_status=200), False),
        (stripe.AuthenticationError('auth'), False),
        (stripe.PermissionError('forbidden'), False),
        (stripe.InvalidRequestError('missing', 'id', code='resource_missing'), False),
    ],
)
def test_only_read_outage_starts_access(env, error, allowed):
    enroll(env)
    env.provider.side_effect = error
    wake(env)
    assert (effective().plan == PlanType.plus) == allowed


def _fail_receipt_io(monkeypatch, where):
    fail = Mock(side_effect=TimeoutError)
    if where == 'db':
        monkeypatch.setattr(receipts, 'check', fail)
    elif where == 'queue':
        monkeypatch.setattr(renewal.cloud_tasks, 'enqueue_named_task', fail)
    elif where == 'redis':
        monkeypatch.setattr(renewal, 'read_billing_db', AsyncMock(side_effect=ConnectionError))
    else:
        monkeypatch.setattr(renewal, 'read_billing_stripe', AsyncMock(side_effect=stripe.APIConnectionError('worker')))


@pytest.mark.parametrize('where', ['db', 'queue', 'redis', 'executor'])
def test_unrelated_failures_never_grant(env, monkeypatch, where):
    enroll(env)
    _fail_receipt_io(monkeypatch, where)
    with pytest.raises((TimeoutError, ConnectionError, stripe.APIConnectionError)):
        wake(env)
    assert effective().plan == PlanType.basic


@pytest.mark.parametrize(
    'change',
    [
        {'status': 'canceled'},
        {'status': 'past_due'},
        {'status': 'paused'},
        {'status': 'unpaid'},
        {'status': 'trialing'},
        {'cancel_at_period_end': True},
        {'cancel_at': END},
        {'pause_collection': {'behavior': 'void'}},
        {'trial_end': END},
        {'schedule': 'sched_any'},
        {'discounts': ['di_promo']},
        {'metadata': {'uid': UID, 'app_id': 'creator'}},
        {'metadata': {'uid': UID, 'prepaid_code_redemption': '1'}},
        {'metadata': {'uid': 'other'}},
        {'metadata': {}},
        {'customer': 'cus_other'},
        {'id': 'sub_other'},
        {'latest_invoice': 'in_unverified'},
        {'items': {'data': []}},
    ],
)
def test_explicit_negative_or_unverified_reply_closes_existing_access(env, change):
    enroll(env)
    wake(env)
    env.provider.side_effect = None
    env.provider.return_value = dict(live(END), **change)
    wake(env, 120)
    assert effective().plan == PlanType.basic
    assert env.user['subscription']['current_period_end'] == END
    env.provider.side_effect = stripe.APIConnectionError('again')
    wake(env, 600)
    assert env.provider.call_count == 2 and effective().plan == PlanType.basic


@pytest.mark.parametrize(
    'change',
    [
        {'paid': False},
        {'status': 'open'},
        {'amount_paid': 0},
        {'paid_out_of_band': True},
        {'billing_reason': 'subscription_create'},
        {'post_payment_credit_notes_amount': 1},
        {'lines': {'has_more': True}},
        {'charge': 'ch_unexpanded'},
        {'subscription_details': {}},
        {'subscription_details': {'metadata': {'uid': '../other'}}},
    ],
)
def test_no_inference_from_active(env, change):
    sub = live()
    sub['latest_invoice'].update(change)
    assert policy.verified_period(UID, SID, sub, END - 1) is None
    assert not wake(env) and not env.provider.called
    assert effective().plan == PlanType.basic


@pytest.mark.parametrize('change', [{'refunded': True}, {'disputed': True}, {'amount_refunded': 1}, {'paid': False}])
def test_charge_must_still_be_paid(env, change):
    sub = live()
    sub['latest_invoice']['charge'].update(change)
    assert policy.verified_period(UID, SID, sub, END - 1) is None


@pytest.mark.parametrize(
    'change',
    [
        {'stripe_customer_id': 'cus_other'},
        {'subscription_promo': {'plan': 'plus'}},
        {'stripe_renewal_state': {'subscription_id': SID, 'cancel_at_period_end': True}},
        {'stripe_renewal_state': {'subscription_id': SID, 'cancel_at_period_end': False, 'revision': 'changed'}},
        {'provider': 'play'},
        {'plan': 'operator'},
        {'plan': 'basic'},
        {'stripe_subscription_id': 'sub_new'},
        {'stripe_subscription_id': None},
        {'cancel_at_period_end': True},
        {'prepaid': True},
        {'current_price_id': 'price_other'},
        {'trial_end': END},
        {'current_period_start': END - 5},
        {'current_period_end': END - 30},
    ],
)
def test_no_access_for_rebound_or_ineligible_user_even_with_warm_row(env, change):
    enroll(env)
    wake(env)
    original = Subscription(**env.user['subscription'])
    target = (
        env.user
        if change.keys() & {'stripe_customer_id', 'subscription_promo', 'stripe_renewal_state'}
        else env.user['subscription']
    )
    target.update(change)
    assert not receipts.access(UID, original)
    assert not wake(env, 120) and env.provider.call_count == 1


def test_replay_ownership_deletion_and_missing_account(env):
    enroll(env)
    assert (receipts.COLLECTION, 'uid', ()) in owner_data_registry.owner_stores()
    records = [row for key, row in env.db.rows.items() if key[0] == receipts.COLLECTION]
    assert len(records) == 4 and all(row['uid'] == UID for row in records)
    wake(env)
    env.db.rows['users', 'other'] = deepcopy(env.user)
    assert users.get_user_valid_subscription('other', provision=False).plan == PlanType.basic
    env.db.rows['account_deletions', UID] = {'wipe_status': 'pending'}
    assert effective().plan == PlanType.basic
    assert not wake(env, 120)
    env.db.rows.pop(USER)
    assert not wake(env, 600)
    assert USER not in env.db.rows


@pytest.mark.parametrize(
    'kind,obj',
    [
        ('invoice.payment_failed', {'subscription': SID}),
        ('invoice.voided', {'subscription': SID}),
        ('charge.refunded', {'id': invoice(live())['charge']}),
        ('charge.dispute.created', {'charge': invoice(live())['charge']}),
        ('credit_note.created', {'invoice': invoice(live())['id']}),
        ('customer.subscription.deleted', {'id': SID}),
        ('customer.subscription.updated', dict(live(), status='past_due')),
        ('customer.subscription.updated', dict(live(), cancel_at_period_end=True)),
    ],
)
def test_negative_webhook_wins_against_inflight_outage(env, kind, obj):
    enroll(env)
    wake(env)
    claim = receipts.check
    env.now = END + 120
    pending = claim(UID, SID, END, claim=True)
    asyncio.run(renewal.observe_negative(dict(type=kind, data=dict(object=obj))))
    assert not receipts.finish(UID, SID, pending, next_due=END + 600)
    assert effective().plan == PlanType.basic


def _check_paid_refresh(env, monkeypatch, expected_plan):
    renewed = live(END)
    direct = Mock(return_value=SimpleNamespace(to_dict=lambda: renewed))
    persist = Mock()
    monkeypatch.setattr(stripe.Subscription, 'retrieve', direct)
    monkeypatch.setattr(subscription.stripe_uid_heal, 'stripe_binding_guard', lambda uid: False)
    monkeypatch.setattr(subscription, '_persist_reconciled_subscription', persist)
    stored = Subscription(**env.user['subscription'])
    result = asyncio.run(subscription.reconcile_basic_plan_with_stripe(UID, stored))
    assert result.plan == expected_plan and result.current_period_end == END + MONTH
    direct.assert_called_once_with(SID)
    persist.assert_called_once_with(UID, result, CUSTOMER)


def test_stopped_receipt_does_not_block_normal_healing_after_successful_payment_retry(env, monkeypatch):
    enroll(env)
    wake(env)
    asyncio.run(renewal.observe_negative(dict(type='invoice.payment_failed', data=dict(object={'subscription': SID}))))
    assert effective().plan == PlanType.basic
    assert env.db.rows[PROOF]['stopped']
    # The payment retry succeeds. A delayed webhook must not hide a now-current paid period.
    _check_paid_refresh(env, monkeypatch, PlanType.plus)
    assert env.db.rows[PROOF]['stopped']
    assert env.provider.call_count == 1


def test_recovery_is_contiguous_idempotent_and_old_results_obsolete(env):
    enroll(env)
    wake(env)
    old = deepcopy(env.db.rows[PROOF])
    env.provider.side_effect = None
    env.provider.return_value = live(END)
    wake(env, 120)
    assert effective().current_period_end == END + MONTH
    assert env.user['subscription']['current_period_start'] == END
    assert not receipts.finish(UID, SID, old)
    receipts.revoke(invoice(live())['charge'])
    assert not env.db.rows[PROOF].get('stopped')
    assert not wake(env, 600)
    assert env.provider.call_count == 2


def test_direct_success_racing_a_new_plan_does_not_overwrite_it(env):
    enroll(env)

    def changed(sid):
        env.user['subscription'].update(plan='operator', current_period_end=END + 999)
        return live(END)

    env.provider.side_effect = changed
    wake(env)
    assert effective().plan == PlanType.operator
    assert env.user['subscription']['current_period_end'] == END + 999


def test_failed_schedule_on_direct_payment_keeps_current_wake_retryable(env, monkeypatch):
    enroll(env)
    env.provider.side_effect = None
    env.provider.return_value = live(END)
    with monkeypatch.context() as patch:
        patch.setattr(renewal.cloud_tasks, 'enqueue_named_task', Mock(side_effect=TimeoutError))
        with pytest.raises(HTTPException) as exc:
            wake(env)
        assert exc.value.status_code == 503
    assert env.db.rows[PROOF]['period']['end'] == END
    assert effective().plan == PlanType.basic
    env.now = END + 31
    assert asyncio.run(renewal.reconcile(UID, SID, END, due=END))
    assert effective().current_period_end == END + MONTH
    assert any(task['end'] == END + MONTH for _, task in env.tasks.values())


def test_long_period_uses_named_bounded_relays(env):
    env.now = END - 365 * 86400 + 1
    env.user['subscription']['current_period_start'] = env.now - 1
    env.provider.return_value = live(env.now - 1, 365 * 86400)
    asyncio.run(renewal.invoice_subscription(invoice(env.provider.return_value), SID))
    env.provider.reset_mock()
    while env.now < END:
        next_at, payload = list(env.tasks.values())[-1]
        assert env.now < next_at <= env.now + renewal.HOP
        if next_at == END:
            break
        env.now = next_at
        asyncio.run(renewal.reconcile(**payload))
    assert not env.provider.called


def test_lease_takeover_and_old_task_ignore(env):
    enroll(env)
    old = receipts.check(UID, SID, END, claim=True)
    assert not receipts.check(UID, SID, END, claim=True).get('claimed')
    env.now += 31
    assert asyncio.run(renewal.reconcile(UID, SID, END, due=END))
    assert not receipts.finish(UID, SID, old, next_due=END + 600)
    assert env.db.rows[PROOF]['due'] == END + 120
    env.now += 150
    assert effective().plan == PlanType.plus
    assert asyncio.run(renewal.reconcile(UID, SID, END, due=END))
    assert env.provider.call_count == 1
    assert asyncio.run(renewal.reconcile(UID, SID, END, due=END + 120))
    assert effective().plan == PlanType.plus


@pytest.mark.parametrize('error', [TimeoutError(), ServiceUnavailable('queue down')])
def test_delayed_recheck_queue_timeout_keeps_existing_access_and_worker_retry(env, monkeypatch, error, caplog):
    enroll(env)
    assert wake(env)
    due = END + 120
    env.now = due + 3600
    stored = Subscription(**env.user['subscription'])
    enqueue = Mock(side_effect=error)
    monkeypatch.setattr(renewal.cloud_tasks, 'enqueue_named_task', enqueue)
    result = asyncio.run(subscription.reconcile_basic_plan_with_stripe(UID, stored))
    assert result.plan == PlanType.plus
    assert env.db.rows[PROOF]['due'] == due
    assert env.db.rows[PROOF]['failed_at'] == END
    env.now += 31
    assert 'reason=enqueue_failed' in caplog.text
    with pytest.raises(type(error)):
        asyncio.run(renewal.reconcile(UID, SID, END, due=due))
    assert effective().plan == PlanType.plus
    assert enqueue.call_count == 2
    env.now = END + policy.CAP
    assert effective().plan == PlanType.basic


def test_two_customers_same_owner_cannot_share_grace_or_overwrite_new_binding(env):
    enroll(env)
    assert wake(env)
    assert effective().plan == PlanType.plus
    previous = Subscription(**env.user['subscription'])
    env.now = END + 120 + 3600
    env.user['stripe_customer_id'] = 'cus_second'
    env.user['subscription'].update(stripe_subscription_id='sub_second')
    assert effective().plan == PlanType.basic
    assert not receipts.access(UID, previous)
    env.user['subscription'].update(plan='operator', current_period_start=END, current_period_end=END + MONTH)
    paid = deepcopy(env.user)
    assert not asyncio.run(renewal.reconcile(UID, SID, END, due=END + 120))
    asyncio.run(renewal.observe_negative(dict(type='invoice.payment_failed', data=dict(object={'subscription': SID}))))
    assert env.user == paid and effective().plan == PlanType.operator
    assert env.provider.call_count == 1


@pytest.mark.parametrize(
    'kind,obj',
    [
        ('invoice.payment_failed', {'subscription': SID}),
        ('customer.subscription.deleted', {'id': SID}),
        ('charge.refunded', {'id': invoice(live())['charge']}),
        ('charge.dispute.created', {'charge': invoice(live())['charge']}),
    ],
    ids=['card_declined', 'cancelled', 'refunded', 'disputed'],
)
def test_negative_event_during_delayed_recheck_stops_access_even_after_replay(env, kind, obj):
    enroll(env)
    assert wake(env)
    env.now = END + 120 + 3600
    assert effective().plan == PlanType.plus
    event = dict(type=kind, created=env.now, data=dict(object=obj))
    asyncio.run(renewal.observe_negative(event))
    assert effective().plan == PlanType.basic
    # A late copy of an older active snapshot and the overdue worker must not undo the stop.
    asyncio.run(
        renewal.observe_negative(dict(type='customer.subscription.updated', created=END, data=dict(object=live())))
    )
    assert not asyncio.run(renewal.reconcile(UID, SID, END, due=END + 120))
    assert effective().plan == PlanType.basic
    assert env.provider.call_count == 1


def test_an_unrelated_charge_cannot_transfer_or_restore_access(env):
    enroll(env)
    wake(env)
    for customer, plan in [('cus_different', PlanType.plus), (CUSTOMER, PlanType.basic)]:
        obj = dict(customer=customer, invoice='in_next', id='ch_next')
        asyncio.run(renewal.observe_negative(dict(type='charge.failed', data=dict(object=obj))))
        assert effective().plan == plan


def test_binding_and_switch_off_never_record_proof(env, monkeypatch):
    standard = Mock(return_value=live())
    monkeypatch.setattr(stripe.Subscription, 'retrieve', standard)
    del env.db.rows[SWITCH]
    asyncio.run(renewal.invoice_subscription(invoice(live()), SID))
    monkeypatch.delenv('STRIPE_RENEWAL_TASKS_QUEUE')
    asyncio.run(renewal.invoice_subscription(invoice(live()), SID))
    assert standard.call_count == 2 and not env.provider.called
    assert not env.tasks and PROOF not in env.db.rows


def test_stale_paid_delivery_after_lapse_cannot_start_or_reset_clock(env, monkeypatch):
    enroll(env)
    wake(env)
    state = deepcopy(env.db.rows[PROOF])
    env.now = END + 30
    monkeypatch.setattr(stripe.Subscription, 'retrieve', Mock(return_value=live()))
    asyncio.run(renewal.invoice_subscription(invoice(live()), SID))
    assert state == env.db.rows[PROOF]
    assert env.user['subscription']['current_period_end'] == END
    monkeypatch.setattr(stripe.Subscription, 'retrieve', Mock(return_value=dict(live(), status='past_due')))
    asyncio.run(renewal.invoice_subscription(invoice(live()), SID))
    assert effective().plan == PlanType.basic


def test_only_bounded_sdk_call_can_trigger_temporary_mode(monkeypatch):
    provider = Mock()
    client = Mock(return_value=(provider, TimeoutError))
    monkeypatch.setattr(renewal, 'bounded_stripe_client', client)
    monkeypatch.setattr(stripe, 'api_key', 'synthetic')
    token = renewal.request_read_budget.set(SimpleNamespace(rpc_timeout=lambda: 0.4))
    try:
        assert renewal._probe(SID) == ('deferred', None)
        client.assert_not_called()
    finally:
        renewal.request_read_budget.reset(token)
    token = renewal.request_read_budget.set(SimpleNamespace(rpc_timeout=lambda: 4.0))
    try:
        for cause, retryable in [(PermissionError(), False), (ValueError(), False), (TimeoutError(), True)]:
            failure = stripe.APIConnectionError('read', should_retry=retryable)
            failure.__cause__ = cause
            provider.subscriptions.retrieve.side_effect = failure
            outcome, _ = renewal._probe(SID)
            assert (outcome == 'temporary') == retryable
            client.assert_called_with(3, 'synthetic')
            provider.subscriptions.retrieve.assert_called_with(SID, params={'expand': ['latest_invoice.charge']})
    finally:
        renewal.request_read_budget.reset(token)


@pytest.mark.parametrize('kind', ['charge.refunded', 'charge.dispute.created', 'credit_note.created'])
@pytest.mark.parametrize('order', ['before_paid', 'after_paid', 'during_read'])
def test_renewal_reversal_vetoes_late_signed_payment_and_inflight_read(env, kind, order):
    enroll(env)
    wake(env)
    paid = invoice(live(END))
    obj = dict(id=paid['charge'], charge=paid['charge'], invoice=paid['id'])
    event = dict(type=kind, created=END, data=dict(object=obj))
    if order == 'before_paid':
        asyncio.run(renewal.observe_negative(event))
    if order == 'during_read':

        def race(sid):
            receipts.revoke(paid['id'] if kind == 'credit_note.created' else paid['charge'])
            return live(END)

        env.provider.side_effect = race
        asyncio.run(renewal.invoice_subscription(paid, SID))
    else:
        with pytest.raises(stripe.APIConnectionError):
            asyncio.run(renewal.invoice_subscription(paid, SID))
        if order == 'after_paid':
            assert env.user['subscription']['current_period_end'] == END
            asyncio.run(renewal.observe_negative(event))
    assert env.user['subscription']['current_period_end'] == END
    assert effective().plan == PlanType.basic
    env.provider.side_effect = None
    env.provider.return_value = live(END)
    asyncio.run(renewal.invoice_subscription(paid, SID))
    assert effective().plan == PlanType.basic
    assert env.user['subscription']['current_period_end'] == END


@pytest.mark.parametrize('status', ['draft', 'open'])
def test_unattempted_invoice_can_only_continue_existing_outage(env, status):
    enroll(env)
    wake(env)
    pending = live(END)
    pending['latest_invoice'].update(
        status=status,
        paid=False,
        attempted=False,
        attempt_count=0,
        charge=None,
        amount_paid=0,
        amount_remaining=100,
    )
    env.provider.side_effect = None
    env.provider.return_value = pending
    assert wake(env, 120)
    assert effective().plan == PlanType.plus
    assert env.db.rows[PROOF]['failed_at'] == END
    assert env.db.rows[PROOF]['due'] == END + 600
    assert env.user['subscription']['current_period_end'] == END
    pending['latest_invoice'].update(attempted=True, attempt_count=1)
    assert wake(env, 600)
    assert effective().plan == PlanType.basic


def test_draft_invoice_without_prior_stripe_outage_never_grants(env):
    enroll(env)
    pending = live(END)
    pending['latest_invoice'].update(
        status='draft',
        paid=False,
        attempted=False,
        attempt_count=0,
        charge=None,
        amount_paid=0,
        amount_remaining=100,
    )
    env.provider.side_effect = None
    env.provider.return_value = pending
    assert wake(env)
    assert effective().plan == PlanType.basic


@pytest.mark.parametrize('source', ['paid_webhook', 'subscription_refresh'])
def test_after_72_hours_only_confirmed_renewal_restores_pro(env, monkeypatch, source):
    monkeypatch.delenv('STRIPE_PLUS_MONTHLY_PRICE_ID')
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', PRICE)
    env.user['subscription']['plan'] = 'unlimited_v2'
    enroll(env)
    assert wake(env)
    assert effective().plan == PlanType.unlimited_v2
    assert not wake(env, policy.CAP)
    assert effective().plan == PlanType.basic
    env.now += 60
    renewed = live(END)
    env.provider.side_effect = None
    env.provider.return_value = renewed
    # Provider recovery alone does not run any check past the deadline.
    assert effective().plan == PlanType.basic
    assert env.provider.call_count == 1
    if source == 'paid_webhook':
        asyncio.run(renewal.invoice_subscription(invoice(renewed), SID))
        assert effective().plan == PlanType.unlimited_v2
        assert effective().current_period_end == END + MONTH
    else:
        _check_paid_refresh(env, monkeypatch, PlanType.unlimited_v2)


def test_switch_off_and_missing_binding_leave_only_original_paid_dates(env, monkeypatch):
    before = deepcopy(env.user)
    enroll(env)
    wake(env)
    assert effective().plan == PlanType.plus
    env.db.rows[SWITCH]['disabled'] = True
    assert effective().plan == PlanType.basic
    assert env.user == before
    env.db.rows[SWITCH]['disabled'] = False
    monkeypatch.delenv('STRIPE_RENEWAL_TASKS_QUEUE')
    assert effective().plan == PlanType.basic
    assert env.user == before and env.user['subscription']['current_period_end'] == END


def test_unmatched_reversal_records_expiry_only_when_enabled(env):
    charge = invoice(live())['charge']
    key = (receipts.STOPS, policy.digest(charge))
    env.db.rows[SWITCH]['disabled'] = True
    receipts.revoke(charge)
    assert key not in env.db.rows
    env.db.rows[SWITCH]['disabled'] = False
    receipts.revoke(charge)
    assert set(env.db.rows[key]) == {'expires_at'}
    assert env.db.rows[key]['expires_at'].timestamp() == env.now + 7 * 86400
    asyncio.run(renewal.invoice_subscription(invoice(live()), SID))
    assert PROOF not in env.db.rows and not env.tasks


@pytest.mark.parametrize('reversed_charge', [False, True])
def test_recovered_stripe_still_on_original_paid_term(env, reversed_charge):
    enroll(env)
    assert wake(env)
    old = live()
    old['latest_invoice']['charge']['refunded'] = reversed_charge
    env.provider.side_effect = None
    env.provider.return_value = old
    assert wake(env, 120)
    if reversed_charge:
        assert effective().plan == PlanType.basic
        return
    assert effective().plan == PlanType.plus
    assert env.db.rows[PROOF]['failed_at'] == END
    assert env.db.rows[PROOF]['due'] == END + 600
    env.provider.side_effect = stripe.APIConnectionError('offline')
    assert wake(env, 600)
    assert effective().plan == PlanType.plus
    env.now = END + policy.CAP
    assert effective().plan == PlanType.basic


@pytest.mark.parametrize('existing', [False, True])
def test_exhausted_app_budget_never_starts_or_ends_an_allowance(env, existing):
    enroll(env)
    if existing:
        assert wake(env)
        env.now = END + 120
    budget = ListReadBudget.for_request(None, route='user_subscription', seconds=0.4)
    token = renewal.request_read_budget.set(budget)
    try:
        assert asyncio.run(renewal.reconcile(UID, SID, END))
    finally:
        renewal.request_read_budget.reset(token)
    assert env.provider.call_count == int(existing)
    assert env.db.rows[PROOF].get('failed_at') == (END if existing else None)
    assert env.db.rows[PROOF]['due'] == env.now
    assert effective().plan == (PlanType.plus if existing else PlanType.basic)


def test_one_release_for_verified_period_advance(env):
    enroll(env)
    wake(env)
    assert not any(k[0] == 'go_paid_releases' for k in env.db.rows)
    env.provider.side_effect = None
    env.provider.return_value = live(END)
    wake(env, 120)
    assert effective().current_period_end == END + MONTH
    asyncio.run(renewal.invoice_subscription(invoice(live(END)), SID))
    assert [r['uid'] for k, r in env.db.rows.items() if k[0] == 'go_paid_releases'] == [UID]


@pytest.mark.parametrize('condition', ['claimed', 'unattempted', 'deferred'])
def test_allow_regular_paid_repair_when_no_allowance(env, monkeypatch, condition):
    enroll(env)
    if condition == 'claimed':
        assert receipts.check(UID, SID, END, claim=True)['claimed']
    if condition == 'unattempted':
        pending = live(END)
        pending['latest_invoice'].update(
            status='draft',
            paid=False,
            attempted=False,
            attempt_count=0,
            charge=None,
            amount_paid=0,
            amount_remaining=100,
        )
        env.provider.side_effect = None
        env.provider.return_value = pending
    if condition == 'deferred':
        monkeypatch.setattr(renewal, '_probe', lambda sid: ('deferred', None))
    _check_paid_refresh(env, monkeypatch, PlanType.plus)


@pytest.mark.parametrize('kind', ['charge.dispute.created', 'charge.refunded', 'credit_note.created'])
def test_pending_reference_vetoes_reenrollment(env, kind):
    enroll(env)
    wake(env)
    new = live(END)
    paid = invoice(new)
    with pytest.raises(stripe.APIConnectionError):
        asyncio.run(renewal.invoice_subscription(paid, SID))
    assert len(env.db.rows[PROOF]['pending']) == 2
    env.user['subscription'].update(current_period_start=END, current_period_end=END + MONTH)
    proof = policy.verified_period(UID, SID, new, END)
    assert proof
    obj = dict(id=paid['charge'], charge=paid['charge'], invoice=paid['id'])
    asyncio.run(renewal.observe_negative(dict(type=kind, created=END, data=dict(object=obj))))
    assert env.db.rows[PROOF]['stopped']
    assert not receipts.confirm(UID, SID, proof, verified=True)
    assert env.db.rows[PROOF]['stopped']


def test_worker_keeps_retry_when_next_due_crossed_before_write(env):
    enroll(env)
    env.enqueue_delay = 120
    with pytest.raises(HTTPException) as exc:
        wake(env)
    assert exc.value.status_code == 503
    assert env.db.rows[PROOF]['due'] == END
    env.enqueue_delay = 0
    assert asyncio.run(renewal.reconcile(UID, SID, END, due=END))
    assert env.db.rows[PROOF]['due'] == END + 600


@pytest.mark.parametrize('where', ['db', 'queue', 'redis', 'executor'])
def test_receipt_error_leaves_paid_repair_available_in_same_get(env, monkeypatch, where, caplog):
    enroll(env)
    env.provider.side_effect = None
    env.provider.return_value = live(END)
    _fail_receipt_io(monkeypatch, where)
    _check_paid_refresh(env, monkeypatch, PlanType.plus)
    assert 'from=stripe_renewal to=subscription_refresh' in caplog.text
    assert 'failed_at' not in env.db.rows[PROOF]
    assert env.db.rows[PROOF]['period']['end'] == END


@pytest.mark.parametrize('lease_busy', [False, True])
def test_new_wake_before_due_commit_can_take_over_after_lease(env, lease_busy):
    enroll(env)
    # The next task has been queued but the GET that held the claim did not save its new due.
    env.now = END + (119 if lease_busy else 0)
    assert receipts.check(UID, SID, END, claim=True)['claimed']
    env.now = END + 120
    if lease_busy:
        with pytest.raises(HTTPException) as exc:
            asyncio.run(renewal.reconcile(UID, SID, END, due=END + 120))
        assert exc.value.status_code == 503
        assert not env.provider.called
        env.now += 31
    assert asyncio.run(renewal.reconcile(UID, SID, END, due=END + 120))
    assert env.provider.call_count == 1
    assert env.db.rows[PROOF]['due'] == END + 600
    assert effective().plan == PlanType.plus


@pytest.mark.parametrize('lead', [1, 1 + renewal.HOP])
def test_early_wake_cannot_acknowledge_its_own_duplicate(env, monkeypatch, lead):
    enroll(env)
    env.now = END - lead
    monkeypatch.setattr(renewal.cloud_tasks, 'enqueue_named_task', Mock(return_value=False))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(renewal.reconcile(UID, SID, END, due=END))
    assert exc.value.status_code == 503 and not env.provider.called
    env.now = END
    assert asyncio.run(renewal.reconcile(UID, SID, END, due=END))
    assert effective().plan == PlanType.plus
