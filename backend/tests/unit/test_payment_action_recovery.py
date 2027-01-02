"""Exercise the verified webhook, real shared invoice claim and quiet-hour drain without live services."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import fakeredis
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import payment
from utils import payment_action_recovery as recovery

FAILED = 'invoice.payment_failed'
ACTION = 'invoice.payment_action_required'


@pytest.fixture
def lane(monkeypatch):
    monkeypatch.delenv('STRIPE_PAYMENT_ACTION_RECOVERY_ENABLED', raising=False)
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'false')
    state = SimpleNamespace(
        invoice={
            'id': 'in_live',
            'status': 'open',
            'amount_due': 900,
            'amount_remaining': 900,
            'billing_reason': 'subscription_cycle',
            'customer': 'cus_live',
            'subscription': 'sub_live',
            'hosted_invoice_url': 'https://invoice.stripe.com/i/private-token',
            'payment_intent': {'status': 'requires_action'},
        },
        sub={
            'id': 'sub_live',
            'customer': 'cus_live',
            'latest_invoice': 'in_live',
            'metadata': {'uid': 'private-owner'},
            'collection_method': 'charge_automatically',
            'status': 'past_due',
            'cancel_at_period_end': False,
        },
        stored=SimpleNamespace(stripe_subscription_id='sub_live', provider=None, prepaid=False),
        fields={'time_zone': 'Asia/Kolkata', 'stripe_customer_id': 'cus_live'},
        hour=15,
        redis=fakeredis.FakeRedis(),
        sent=[],
        deleting=False,
        kind=FAILED,
    )
    state.read = Mock(return_value=SimpleNamespace(to_dict=lambda: state.invoice))
    state.subscription = Mock(return_value=SimpleNamespace(to_dict=lambda: state.sub))
    client = SimpleNamespace(
        invoices=SimpleNamespace(retrieve=state.read), subscriptions=SimpleNamespace(retrieve=state.subscription)
    )
    state.factory = Mock(return_value=(client, TimeoutError))
    monkeypatch.setattr(recovery.stripe, 'api_key', 'sk_test_synthetic')
    monkeypatch.setattr(recovery.billing_reads, '_stripe_client', state.factory)
    monkeypatch.setattr(
        recovery.users, 'get_existing_user_subscription_and_fields', lambda *_: (state.stored, state.fields)
    )
    monkeypatch.setattr(recovery.redis_db, 'r', state.redis)
    monkeypatch.setattr(recovery.push, 'local_hour', lambda zone: state.hour)
    monkeypatch.setattr(recovery, 'account_deletion_blocks_user_work', lambda uid: state.deleting)
    monkeypatch.setattr(payment, 'account_deletion_blocks_user_work', lambda uid: state.deleting)
    monkeypatch.setattr(
        payment.stripe_utils, 'cancel_subscription_for_account_deletion', lambda *_: pytest.fail('cancel')
    )
    monkeypatch.setattr(payment.auto_monthly_runner, 'rule_active', lambda: False)

    def dispatch(intent):
        state.sent.append(intent)
        return SimpleNamespace(delivered=1)

    async def observe(event):
        pass

    def parse(payload, signature):
        # Only the verified event's invoice id may be used for the lookup.
        assert signature == 'fixture'
        stale = {'id': 'in_live', 'status': 'paid', 'subscription': 'sub_stale', 'metadata': {'uid': 'wrong'}}
        return {'type': state.kind, 'id': 'evt_live', 'data': {'object': stale}}

    monkeypatch.setattr(payment, 'observe_verified_event', observe)
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', parse)
    monkeypatch.setattr(recovery, 'dispatch_notification', dispatch)
    app = FastAPI()
    app.include_router(payment.router)
    with TestClient(app) as client:

        def post(kind=FAILED):
            state.kind = kind
            return client.post('/v1/stripe/webhook', json={}, headers={'stripe-signature': 'fixture'}).status_code

        state.post = post
        yield state


@pytest.mark.parametrize(
    'kind,intent',
    [(ACTION, None), (FAILED, {'status': 'requires_action'}), (FAILED, {'next_action': {'type': 'use_stripe_sdk'}})],
)
def test_actionable_events_use_live_owner_shared_claim_and_safe_tap(lane, kind, intent, caplog):
    lane.invoice['payment_intent'] = intent
    lane.sub['status'] = 'active'
    with caplog.at_level(logging.INFO, logger=recovery.__name__):
        assert lane.post(kind) == 200
        lane.read.assert_called_once_with('in_live', params={'expand': ['payment_intent']})
        lane.subscription.assert_called_once_with('sub_live')
        assert lane.post(ACTION) == 200
        assert lane.post(kind) == 200
    assert len(lane.sent) == 1
    push = lane.sent[0]
    assert push.user_id == 'private-owner'
    assert push.title == 'Verify your payment'
    assert 'Settings → Plan & Usage' in push.body
    assert push.data == {'type': 'payment_issue', 'navigate_to': '/conversations'}
    assert not recovery.redis_db.claim_payment_recovery_notification('private-owner', 'in_live')
    assert 'outcome=accepted' in caplog.text and 'outcome=duplicate' in caplog.text
    assert all(value not in caplog.text for value in ('private-owner', 'private-token', 'invoice.stripe.com'))


@pytest.mark.parametrize(
    'intent', [None, 'pi_unexpanded', {'status': 'requires_payment_method'}, {'status': 'succeeded'}]
)
def test_normal_failure_does_not_claim(lane, intent):
    lane.invoice['payment_intent'] = intent
    assert lane.post() == 200
    assert not lane.sent and not lane.redis.keys()


@pytest.mark.parametrize(
    'changes',
    [
        {'status': 'paid'},
        {'status': 'void'},
        {'amount_due': 0},
        {'amount_remaining': 0},
        {'id': 'in_other'},
        {'customer': 'cus_other'},
        {'billing_reason': 'manual'},
        {'hosted_invoice_url': None},
        {'hosted_invoice_url': 'https://invoice.stripe.com@evil.test/a'},
        {'hosted_invoice_url': 'http://invoice.stripe.com/i/test'},
        {'hosted_invoice_url': 'https://invoice.stripe.com/'},
    ],
)
def test_native_event_also_needs_live_payable_hosted_invoice(lane, changes):
    lane.invoice.update(changes)
    assert lane.post(ACTION) == 200
    assert not lane.sent and not lane.redis.keys()


@pytest.mark.parametrize(
    'changes',
    [
        {'metadata': {}},
        {'metadata': {'app_id': 'app', 'uid': 'private-owner'}},
        {'status': 'canceled'},
        {'cancel_at_period_end': True},
        {'cancel_at': 1234},
        {'latest_invoice': 'in_newer'},
        {'collection_method': 'send_invoice'},
        {'id': 'sub_other'},
    ],
)
def test_unowned_canceled_and_replaced_subscriptions_do_not_claim(lane, changes):
    lane.sub.update(changes)
    assert lane.post() == 200
    assert not lane.sent and not lane.redis.keys()


@pytest.mark.parametrize('reason', ['deleting', 'missing', 'replaced', 'customer', 'unknown_zone'])
def test_account_fences(lane, reason):
    if reason == 'deleting':
        lane.deleting = True
    elif reason == 'missing':
        lane.stored = None
    elif reason == 'replaced':
        lane.stored.stripe_subscription_id = 'sub_new'
    elif reason == 'customer':
        lane.fields['stripe_customer_id'] = 'cus_other'
    else:
        lane.hour = None
    assert lane.post() == 200
    assert not lane.sent and not lane.redis.keys()


@pytest.mark.parametrize('change', ['none', 'paid', 'cancel', 'deleting', 'disabled', 'no_action'])
def test_quiet_hours_defer_unclaimed_then_recheck_live_state(lane, change, monkeypatch):
    lane.hour = 22
    assert lane.post() == lane.post(ACTION) == 200
    assert not lane.sent
    assert not recovery.redis_db.payment_recovery_notification_claimed('private-owner', 'in_live')
    assert lane.redis.zrange(recovery._PENDING, 0, -1) == [b'in_live']
    lane.redis.zadd(recovery._PENDING, {'in_live': int(recovery.time.time()) - 1})
    lane.hour = 10
    if change == 'paid':
        lane.invoice['status'] = 'paid'
    elif change == 'cancel':
        lane.sub['cancel_at_period_end'] = True
    elif change == 'deleting':
        lane.deleting = True
    elif change == 'disabled':
        monkeypatch.setenv('STRIPE_PAYMENT_ACTION_RECOVERY_ENABLED', 'false')
    elif change == 'no_action':
        lane.invoice['payment_intent'] = None
    asyncio.run(recovery.drain())
    assert len(lane.sent) == int(change == 'none')
    assert lane.redis.zcard(recovery._PENDING) == int(change == 'disabled')


@pytest.mark.parametrize('mode', ['off', 'dry_run', 'on'])
def test_invoice_events_respect_first_trial_charge_mode(lane, monkeypatch, mode):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', mode)
    lane.sub.update(trial_end=1000, current_period_start=1000)
    assert lane.post(ACTION) == lane.post(FAILED) == 200
    assert len(lane.sent) == int(mode == 'on')
    assert bool(lane.redis.keys()) == (mode == 'on')


@pytest.mark.parametrize('switch', ['PAYMENT_RECOVERY_NOTIFICATION_ENABLED', 'STRIPE_PAYMENT_ACTION_RECOVERY_ENABLED'])
def test_switch_off_reads_nothing(lane, monkeypatch, switch):
    monkeypatch.setenv(switch, 'false')
    assert lane.post(ACTION) == lane.post(FAILED) == 200
    assert not lane.sent and not lane.redis.keys()
    lane.read.assert_not_called()


def test_removed_subscription_is_final(lane):
    lane.subscription.side_effect = recovery.stripe.InvalidRequestError('missing', 'id', code='resource_missing')
    assert lane.post() == 200
    assert not lane.sent and not lane.redis.keys()


def test_already_claimed_by_generic_decline(lane):
    assert recovery.redis_db.claim_payment_recovery_notification('private-owner', 'in_live')
    assert lane.post() == lane.post(ACTION) == 200
    assert not lane.sent


def test_notification_claim_failure_is_retryable(lane, monkeypatch):
    with monkeypatch.context() as scoped:
        scoped.setattr(recovery.redis_db, 'claim_payment_recovery_notification', Mock(side_effect=ConnectionError))
        assert lane.post() == 503
        assert not lane.sent
    assert lane.post() == 200
    assert len(lane.sent) == 1


def test_stripe_error_retry_is_redacted_and_does_not_claim(lane, caplog):
    lane.read.side_effect = RuntimeError('private-token')
    assert lane.post() == 503
    assert 'private-token' not in caplog.text
    assert not lane.sent and not lane.redis.keys()
    lane.read.side_effect = None
    assert lane.post() == 200
    assert len(lane.sent) == 1


def test_invalid_request_is_terminal_for_drain_only(lane, monkeypatch):
    lane.subscription.side_effect = recovery.stripe.InvalidRequestError('invalid', 'id', code='parameter_invalid_empty')
    lane.redis.zadd(recovery._PENDING, {'in_live': int(recovery.time.time()) - 1})
    record = Mock()
    monkeypatch.setattr(recovery, '_record', record)
    asyncio.run(recovery.drain())
    record.assert_called_once_with('ineligible')
    assert not lane.redis.zcard(recovery._PENDING)
    lane.redis.delete(recovery._PENDING + ':lease')
    asyncio.run(recovery.drain())
    lane.subscription.assert_called_once_with('sub_live')
    assert lane.factory.call_count == 2
    for invocation in lane.factory.call_args_list:
        assert invocation.args == (5.0, 'sk_test_synthetic')
    assert lane.post(ACTION) == 503


def test_missing_key_keeps_invoice_queued(lane, monkeypatch):
    monkeypatch.setattr(recovery.stripe, 'api_key', None)
    lane.redis.zadd(recovery._PENDING, {'in_live': int(recovery.time.time()) - 1})
    asyncio.run(recovery.drain())
    assert lane.redis.zcard(recovery._PENDING) == 1
    lane.factory.assert_not_called()
