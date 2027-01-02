import asyncio
from threading import Lock
from types import SimpleNamespace
from uuid import UUID
from unittest.mock import Mock

import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.testclient import TestClient

from config.plan_catalog import RECOGNIZED_STRIPE_PRICE_PLAN_TYPES
from database import redis_db, stripe_event_ledger
from models.users import PlanType, Subscription
from routers import payment
from utils import notification_dispatch, product_telemetry, stripe_webhook_ledger
from utils.observability import billing_webhook, subscription_events


def _obj(price_id=None, amount=1799, interval='month', status='active', cancel=False, currency='usd'):
    price_id = price_id or next(k for k, v in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items() if v == PlanType.plus)
    return {
        'id': 'sub-fixture',
        'created': 1758700700,
        'status': status,
        'cancel_at_period_end': cancel,
        'metadata': {'uid': 'user-fixture'},
        'items': {
            'data': [
                {
                    'price': {
                        'id': price_id,
                        'currency': currency,
                        'unit_amount': amount,
                        'recurring': {'interval': interval},
                    }
                }
            ]
        },
    }


def _args(**changes):
    args = dict(
        uid='user-fixture',
        stripe_event_id='evt-fixture',
        stripe_event_created=1758700800,
        stripe_event_type='customer.subscription.updated',
        subscription_obj=_obj(),
        previous_paid_subscription_id='sub-fixture',
        resulting_paid_subscription_id='sub-fixture',
    )
    return args | changes


@pytest.fixture
def captures(monkeypatch):
    events = []
    monkeypatch.setattr(product_telemetry, 'emit_product_event', lambda **kw: events.append(kw))
    return events


@pytest.mark.parametrize('prior', [None, 'sub-fixture'])
def test_checkout_before_or_after_activation_has_one_subscription_identity(captures, prior):
    subscription_events.emit_billing_product_event(
        **_args(previous_paid_subscription_id=prior, previous_attributes={'status': 'incomplete'})
    )
    subscription_events.emit_billing_product_event(
        **_args(
            stripe_event_type='customer.subscription.created',
            stripe_event_id='evt-other',
            stripe_event_created=1758700700,
        )
    )
    assert [e['event'] for e in captures] == ['Billing Subscription Started'] * 2
    ids = {e['properties']['$insert_id'] for e in captures}
    assert len({e['properties']['occurred_at'] for e in captures}) == 1
    assert len(ids) == 1
    assert UUID(ids.pop())
    assert all('sub-fixture' not in str(e['properties']) for e in captures)


@pytest.mark.parametrize(
    'previous,status,cancel,expected',
    [
        ({'cancel_at_period_end': False}, 'active', True, 1),
        ({'cancel_at_period_end': False}, 'trialing', True, 1),
        ({'cancel_at_period_end': True}, 'active', True, 0),
        ({'status': 'trialing'}, 'active', True, 0),
        ({'cancel_at_period_end': True}, 'active', False, 0),
    ],
)
def test_scheduled_cancellation_is_a_transition_not_churn(captures, previous, status, cancel, expected):
    billing_webhook.emit_billing_webhook_events(
        **_args(subscription_obj=_obj(status=status, cancel=cancel), previous_attributes=previous)
    )
    assert len(captures) == expected
    if expected:
        assert captures[0]['event'] == 'Billing Subscription Cancellation Scheduled'
        if status == 'trialing':
            assert 'mrr_cents' not in captures[0]['properties']
        else:
            assert captures[0]['properties']['mrr_cents'] == 1799
        assert captures[0]['properties']['is_trial'] is (status == 'trialing')
        assert captures[0]['properties']['reason'] == 'none'


@pytest.mark.parametrize('reverse', [False, True])
def test_paid_price_change_emits_both_tiers_and_monthly_amounts(captures, reverse):
    plus = _obj()
    operator_id = next(k for k, v in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items() if v == PlanType.operator)
    operator = _obj(operator_id, amount=58800, interval='year')
    before, after = (operator, plus) if reverse else (plus, operator)
    billing_webhook.emit_billing_webhook_events(
        **_args(subscription_obj=after, previous_attributes={'items': before['items']})
    )
    assert len(captures) == 1
    e = captures[0]
    assert e['event'] == 'Billing Subscription Plan Changed'
    assert e['properties']['previous_plan'] == ('operator' if reverse else 'plus')
    assert e['properties']['new_plan'] == ('plus' if reverse else 'operator')
    assert e['properties']['mrr_before_cents'] == (4900 if reverse else 1799)
    assert e['properties']['mrr_after_cents'] == (1799 if reverse else 4900)


@pytest.mark.parametrize('prior', [None, {}, {'items': {'data': []}}])
def test_missing_prior_price_does_not_invent_a_plan_change(captures, prior):
    billing_webhook.emit_billing_webhook_events(**_args(previous_attributes=prior))
    assert captures == []


def test_simultaneous_price_and_cancel_transition_emits_both(captures):
    before = _obj()
    previous = {'items': before['items'], 'cancel_at_period_end': False}
    after = _obj(next(k for k, v in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items() if v == PlanType.operator), cancel=True)
    billing_webhook.emit_billing_webhook_events(**_args(subscription_obj=after, previous_attributes=previous))
    assert {e['event'] for e in captures} == {
        'Billing Subscription Plan Changed',
        'Billing Subscription Cancellation Scheduled',
    }


def test_trial_to_active_is_not_another_start(captures):
    billing_webhook.emit_billing_webhook_events(**_args(previous_attributes={'status': 'trialing'}))
    assert captures == []


@pytest.fixture
def isolated_clients(monkeypatch):
    for name in ('POSTHOG_PROJECT_API_KEY', 'POSTHOG_API_KEY', 'POSTHOG_BILLING_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(product_telemetry, '_posthog_clients', {})
    monkeypatch.setattr(product_telemetry, '_invalid_key_logged', False)


def test_no_key_never_constructs_sdk(isolated_clients, monkeypatch):
    monkeypatch.setattr(product_telemetry.importlib, 'import_module', lambda _: pytest.fail('must not construct SDK'))
    product_telemetry.emit_product_event(uid='user', event='Billing Subscription Started', properties={})


def test_billing_uses_shared_client_and_preserves_delivery_metadata(isolated_clients, monkeypatch):
    client = SimpleNamespace(capture=Mock())
    monkeypatch.setattr(product_telemetry, '_injected_client', client)
    product_telemetry.emit_product_event(
        uid='user',
        event='Billing Subscription Started',
        properties={
            '$insert_id': 'uuid-fixture',
            'occurred_at': '2026-10-15T12:00:00Z',
        },
    )
    assert client.capture.call_args.kwargs['uuid'] == 'uuid-fixture'
    assert client.capture.call_args.kwargs['timestamp'].isoformat() == '2026-10-15T12:00:00+00:00'
    assert client.capture.call_args.kwargs['properties']['emitter'] == 'server'


@pytest.fixture
def legacy_binding(monkeypatch):
    monkeypatch.setattr(payment, 'stripe_binding_guard_state', lambda uid: 'legacy')
    monkeypatch.setattr(
        payment.users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (payment.users_db.get_existing_user_subscription(uid), {}),
    )


def test_capture_failure_after_response_preserves_entitlement(legacy_binding, monkeypatch):
    event = {
        'id': 'evt-new',
        'type': 'customer.subscription.updated',
        'created': 1758700800,
        'data': {'object': _obj(), 'previous_attributes': {'status': 'incomplete'}},
    }
    state = {'writes': [], 'captures': 0}

    class Request:
        async def body(self):
            return b'{}'

    class Client:
        def capture(self, **kwargs):
            state['captures'] += 1
            assert state['writes']
            raise RuntimeError('offline SDK failure')

    async def blocking(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(payment, 'run_blocking', blocking)
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *args: event)
    monkeypatch.setattr(payment.users_db, 'get_user_profile', lambda uid: {'uid': uid})
    monkeypatch.setattr(
        payment.users_db,
        'get_existing_user_subscription',
        lambda uid: Subscription(plan=PlanType.plus, stripe_subscription_id='sub-fixture'),
    )
    monkeypatch.setattr(
        payment.users_db, 'update_user_subscription', lambda *args, stripe_write: state['writes'].append(args)
    )
    monkeypatch.setattr(payment.users_db, 'set_stripe_customer_id', lambda *args: None)
    for module, name in [
        (payment, 'set_credits_invalidation_signal'),
        (payment, 'clear_fair_use_on_upgrade'),
        (payment.conversations_db, 'unlock_all_conversations'),
        (payment.memories_db, 'unlock_all_memories'),
        (payment.action_items_db, 'unlock_all_action_items'),
    ]:
        monkeypatch.setattr(module, name, lambda *args: None)
    monkeypatch.setattr(product_telemetry, '_injected_client', Client())

    async def run():
        tasks = BackgroundTasks()
        response = await payment.stripe_webhook(Request(), 'fixture-signature', tasks)
        assert response == {'status': 'success'}
        assert state['writes'][0][1]['plan'] == PlanType.plus.value
        assert state['captures'] == 0
        await tasks()
        assert state['captures'] == 1

    asyncio.run(run())


@pytest.mark.parametrize('failed_status', ['past_due', 'unpaid'])
def test_payment_recovery_is_a_later_distinct_started_event(captures, failed_status):
    initial = _args(
        stripe_event_type='customer.subscription.created',
        stripe_event_id='evt-initial',
        previous_paid_subscription_id=None,
    )
    loss = _args(
        stripe_event_id='evt-loss',
        stripe_event_created=1758700900,
        subscription_obj=_obj(status=failed_status),
        resulting_paid_subscription_id=None,
        previous_attributes={'status': 'active'},
    )
    recovery = _args(
        stripe_event_id='evt-recovery',
        stripe_event_created=1758701000,
        previous_paid_subscription_id=None,
        previous_attributes={'status': failed_status},
    )
    for delivery in (initial, loss, recovery, recovery):
        billing_webhook.emit_billing_webhook_events(**delivery)
    assert [event['event'] for event in captures] == [
        'Billing Subscription Started',
        'Billing Subscription Churned',
        'Billing Subscription Started',
        'Billing Subscription Started',
    ]
    first, churn, recovered, replay = [event['properties'] for event in captures]
    assert recovered['$insert_id'] != first['$insert_id']
    assert first['occurred_at'] < churn['occurred_at'] < recovered['occurred_at']
    assert recovered['$insert_id'] == replay['$insert_id']
    assert recovered['occurred_at'] == replay['occurred_at']


@pytest.mark.parametrize(
    'status,currency',
    [('active', 'usd'), ('active', ' USD '), ('trialing', 'usd'), ('active', 'eur'), ('active', None)],
)
def test_lifecycle_currency_and_trial_gate_catalog_mrr(captures, status, currency):
    billing_webhook.emit_billing_webhook_events(
        **_args(
            stripe_event_type='customer.subscription.created',
            previous_paid_subscription_id=None,
            subscription_obj=_obj(status=status, currency=currency),
        )
    )
    properties = captures[0]['properties']
    assert properties['currency'] == (currency.strip().lower() if currency else 'unknown')
    assert properties['is_trial'] is (status == 'trialing')
    assert properties['billing_measurement'] == (
        'trial_plan_entitlement' if status == 'trialing' else 'paid_plan_entitlement'
    )
    if status != 'trialing' and currency and currency.strip().lower() == 'usd':
        assert properties['mrr_cents'] == 1799
    else:
        assert 'mrr_cents' not in properties


@pytest.mark.parametrize('status,currency', [('trialing', 'usd'), ('active', 'eur'), ('active', None)])
def test_plan_movement_keeps_tiers_but_omits_ineligible_mrr(captures, status, currency):
    before = _obj(status=status, currency=currency)
    operator_id = next(k for k, v in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items() if v == PlanType.operator)
    after = _obj(operator_id, amount=4900, status=status, currency=currency)
    billing_webhook.emit_billing_webhook_events(
        **_args(
            subscription_obj=after,
            previous_attributes={'items': before['items']},
        )
    )
    properties = captures[0]['properties']
    assert properties['previous_plan'] == 'plus'
    assert properties['new_plan'] == 'operator'
    assert properties['currency'] == (currency.strip().lower() if currency else 'unknown')
    assert properties['is_trial'] is (status == 'trialing')
    assert not {'mrr_cents', 'mrr_before_cents', 'mrr_after_cents'} & properties.keys()


def test_annual_catalog_mrr_matches_w2_round_half_up(captures):
    billing_webhook.emit_billing_webhook_events(
        **_args(
            stripe_event_type='customer.subscription.created',
            previous_paid_subscription_id=None,
            subscription_obj=_obj(amount=19990, interval='year'),
        )
    )
    assert captures[0]['properties']['mrr_cents'] == 1666


def _recovery_event(status='past_due', previous_status='active', previous_invoice=None):
    subscription = _obj(status=status)
    subscription.update(
        {
            'collection_method': 'charge_automatically',
            'latest_invoice': 'in-recovery',
            'current_period_start': 1758600000,
        }
    )
    previous = {'status': previous_status}
    if previous_invoice is not None:
        previous['latest_invoice'] = previous_invoice
    return {
        'id': 'evt-recovery-push',
        'type': 'customer.subscription.updated',
        'created': 1758700800,
        'data': {'object': subscription, 'previous_attributes': previous},
    }


@pytest.fixture
def recovery_lane(monkeypatch, legacy_binding):
    monkeypatch.delenv('PAYMENT_RECOVERY_NOTIFICATION_ENABLED', raising=False)
    monkeypatch.delenv('TRIAL_DECLINE_PUSH_MODE', raising=False)
    state = SimpleNamespace(
        calls=[],
        notifications=[],
        current=Subscription(plan=PlanType.plus, stripe_subscription_id='sub-fixture'),
        persist_error=None,
        invoice_error=None,
        claim_error=None,
        claims=set(),
        claim_lock=Lock(),
        markers=[],
        owner_states=[],
        trial_writes=[],
        pending_exists=False,
        pending_reads=0,
        invoice={
            'status': 'open',
            'attempted': True,
            'amount_remaining': 1799,
            'billing_reason': 'subscription_cycle',
        },
    )

    async def run_blocking(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def write(uid, payload, *, stripe_write):
        if state.persist_error:
            raise state.persist_error
        state.calls.append(('write', uid))
        state.current = Subscription.model_validate(payload)

    def retrieve_invoice(invoice_id, **options):
        state.calls.append(('invoice', invoice_id))
        if state.invoice_error:
            raise state.invoice_error
        return SimpleNamespace(to_dict=lambda: dict(state.invoice))

    def claim(uid, invoice_id):
        state.calls.append(('claim', uid, invoice_id))
        if state.claim_error:
            raise state.claim_error
        marker = (uid, invoice_id)
        with state.claim_lock:
            if marker in state.claims:
                return False
            state.claims.add(marker)
            return True

    def notify(intent):
        state.notifications.append(
            {'uid': intent.user_id, 'title': intent.title, 'body': intent.body, 'data': intent.data}
        )

    async def no_telemetry(*args, **kwargs):
        return None

    monkeypatch.setattr(payment, 'run_blocking', run_blocking)
    monkeypatch.setattr(payment, 'record_subscription_event', lambda **kwargs: None)
    monkeypatch.setattr(payment, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(payment.users_db, 'get_user_profile', lambda uid: {'uid': uid})
    monkeypatch.setattr(payment.users_db, 'get_existing_user_subscription', lambda uid: state.current)
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', write)
    monkeypatch.setattr(payment, 'find_active_paid_subscription_for_user', lambda uid, **kw: None)
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', lambda uid: None)
    monkeypatch.setattr(payment, 'funded_processing_enabled', lambda uid: False)
    client = SimpleNamespace(invoices=SimpleNamespace(retrieve=retrieve_invoice))
    monkeypatch.setattr(payment.payment_action_recovery.billing_reads, 'recovery_stripe_client', lambda: client)
    state.graces = []
    monkeypatch.setattr(payment.cloud_admission_grace, 'stamp', lambda *args: state.graces.append(args))
    monkeypatch.setattr(payment, 'claim_payment_recovery_notification', claim)

    def add_pending(*args):
        state.trial_writes.append('marker')
        state.markers.append(args)

    def record_owner_state(*args):
        state.trial_writes.append('state')
        state.owner_states.append(args)

    def pending_exists():
        state.pending_reads += 1
        if isinstance(state.pending_exists, Exception):
            raise state.pending_exists
        return state.pending_exists

    monkeypatch.setattr(payment.trial_decline_store, 'add_pending', add_pending)
    monkeypatch.setattr(payment.trial_decline_store, 'pending_exists', pending_exists)
    monkeypatch.setattr(payment.trial_decline_store, 'record_owner_state', record_owner_state)
    monkeypatch.setattr(payment, 'dispatch_notification', notify)
    monkeypatch.setattr(billing_webhook, 'schedule_billing_webhook_events', no_telemetry)
    return state


@pytest.mark.parametrize(
    'outcome',
    [
        'accepted',
        'deferred',
        'deleting',
        'duplicate',
        'undelivered',
        'ineligible',
        'not_owner',
        'unavailable',
        'unknown_zone',
    ],
)
def test_monthly_authentication_reserves_or_preserves_decline(recovery_lane, monkeypatch, outcome):
    recovery_lane.invoice['payment_intent'] = {'status': 'requires_action'}
    routed = []

    async def recover(invoice_id, explicit, guard):
        routed.append((invoice_id, explicit, guard))
        return outcome

    monkeypatch.setattr(payment.payment_action_recovery, 'handle', recover)
    tasks = BackgroundTasks()
    asyncio.run(payment._handle_stripe_event(_recovery_event(), tasks))
    asyncio.run(tasks())
    assert routed == [('in-recovery', False, payment._deletion_webhook_blocks_entitlement)]
    if outcome in ('unavailable', 'unknown_zone'):
        assert recovery_lane.claims == {('user-fixture', 'in-recovery')}
        assert [row['title'] for row in recovery_lane.notifications] == ['Payment declined']
    else:
        assert not recovery_lane.claims and not recovery_lane.notifications


def test_payment_recovery_push_defaults_on_and_is_scheduled_after_persistence(recovery_lane):
    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_recovery_event(), tasks)
        assert recovery_lane.graces == []
        assert recovery_lane.calls == [
            ('write', 'user-fixture'),
            ('invoice', 'in-recovery'),
            ('claim', 'user-fixture', 'in-recovery'),
        ]
        assert recovery_lane.notifications == []

        await tasks()
        assert recovery_lane.notifications == [
            {
                'uid': 'user-fixture',
                'title': 'Payment declined',
                'body': 'Update your payment method to restore your subscription benefits.',
                'data': {'type': 'payment_issue', 'navigate_to': '/conversations'},
            }
        ]

    asyncio.run(run())


@pytest.mark.parametrize('schedule, pushes', [('sched-fixture', 1), (None, 0)])
def test_declined_scheduled_switch_sends_the_renewal_push(recovery_lane, schedule, pushes):
    recovery_lane.invoice['billing_reason'] = 'subscription_update'
    event = _recovery_event()
    event['data']['object']['schedule'] = schedule

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(event, tasks)
        await tasks()

    asyncio.run(run())
    assert [push['title'] for push in recovery_lane.notifications] == ['Payment declined'] * pushes


def test_payment_recovery_push_off_preserves_persistence_without_invoice_retrieval(recovery_lane, monkeypatch):
    monkeypatch.setenv('PAYMENT_RECOVERY_NOTIFICATION_ENABLED', 'off')

    async def run():
        tasks = BackgroundTasks()
        result = await payment._handle_stripe_event(_recovery_event(), tasks)

        assert result == {'status': 'success'}
        assert recovery_lane.current.plan == PlanType.basic
        assert recovery_lane.current.stripe_subscription_id == 'sub-fixture'
        assert recovery_lane.calls == [('write', 'user-fixture')]
        await tasks()
        assert recovery_lane.notifications == []

    asyncio.run(run())


def test_previous_paid_invoice_cannot_replace_current_failed_invoice(recovery_lane):
    async def run():
        tasks = BackgroundTasks()
        previous_invoice = {
            'status': 'paid',
            'attempted': True,
            'amount_remaining': 0,
            'billing_reason': 'subscription_cycle',
        }
        event = _recovery_event(previous_invoice=previous_invoice)
        await payment._handle_stripe_event(event, tasks)
        assert recovery_lane.calls == [
            ('write', 'user-fixture'),
            ('invoice', 'in-recovery'),
            ('claim', 'user-fixture', 'in-recovery'),
        ]
        await tasks()
        assert len(recovery_lane.notifications) == 1

    asyncio.run(run())


def test_recovery_state_update_does_not_retrieve_or_notify(recovery_lane):
    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_recovery_event(status='unpaid', previous_status='past_due'), tasks)
        assert recovery_lane.calls == [('write', 'user-fixture')]
        await tasks()
        assert recovery_lane.notifications == []

    asyncio.run(run())


def test_failed_persistence_schedules_no_recovery_push(recovery_lane):
    recovery_lane.persist_error = RuntimeError('fixture persistence failure')

    async def run():
        tasks = BackgroundTasks()
        with pytest.raises(RuntimeError, match='fixture persistence failure'):
            await payment._handle_stripe_event(_recovery_event(), tasks)
        assert recovery_lane.graces == []
        assert recovery_lane.calls == []
        await tasks()
        assert recovery_lane.notifications == []

    asyncio.run(run())


def test_invoice_failure_after_persistence_remains_retryable(recovery_lane):
    recovery_lane.invoice_error = RuntimeError('fixture invoice failure')

    async def run():
        tasks = BackgroundTasks()
        with pytest.raises(RuntimeError, match='fixture invoice failure'):
            await payment._handle_stripe_event(_recovery_event(), tasks)
        assert recovery_lane.graces == []
        assert recovery_lane.calls == [('write', 'user-fixture'), ('invoice', 'in-recovery')]
        await tasks()
        assert recovery_lane.notifications == []

    asyncio.run(run())


def test_payment_recovery_claim_uses_atomic_bounded_redis_marker(monkeypatch):
    client = Mock()
    client.set.side_effect = [True, None]
    monkeypatch.setattr(redis_db, 'r', client)

    assert payment.claim_payment_recovery_notification('user-fixture', 'in-recovery') is True
    assert payment.claim_payment_recovery_notification('user-fixture', 'in-recovery') is False
    assert len(client.set.call_args_list) == 2
    for invocation in client.set.call_args_list:
        key, _token = invocation.args
        assert key == 'users:user-fixture:payment_recovery_notification:in-recovery'
        assert invocation.kwargs == {
            'nx': True,
            'ex': redis_db.PAYMENT_RECOVERY_NOTIFICATION_TTL_SECONDS,
        }
    assert redis_db.PAYMENT_RECOVERY_NOTIFICATION_TTL_SECONDS == 90 * 24 * 60 * 60


def test_duplicate_current_invoice_is_suppressed_with_webhook_ledger_off(recovery_lane, monkeypatch):
    event = _recovery_event()

    class Request:
        async def body(self):
            return b'{}'

    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'false')
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *args: event)

    async def run():
        for _ in range(2):
            tasks = BackgroundTasks()
            assert await payment.stripe_webhook(Request(), 'fixture-signature', tasks) == {'status': 'success'}
            await tasks()

        assert len(recovery_lane.notifications) == 1
        assert recovery_lane.claims == {('user-fixture', 'in-recovery')}
        assert recovery_lane.calls.count(('write', 'user-fixture')) == 2
        assert recovery_lane.calls.count(('invoice', 'in-recovery')) == 2
        assert recovery_lane.calls.count(('claim', 'user-fixture', 'in-recovery')) == 2

    asyncio.run(run())


def test_concurrent_duplicate_invoice_claims_schedule_once(recovery_lane, monkeypatch):
    event = _recovery_event()
    subscription_obj = event['data']['object']
    previous_attributes = event['data']['previous_attributes']

    async def run_blocking(executor, fn, *args, **kwargs):
        await asyncio.sleep(0)
        return fn(*args, **kwargs)

    monkeypatch.setattr(payment, 'run_blocking', run_blocking)

    async def schedule():
        tasks = BackgroundTasks()
        await payment._schedule_payment_recovery_notification(
            tasks,
            'user-fixture',
            subscription_obj,
            previous_attributes,
            recovery_lane.current,
            True,
        )
        return tasks

    async def run():
        scheduled = await asyncio.gather(schedule(), schedule())
        for tasks in scheduled:
            await tasks()
        assert len(recovery_lane.notifications) == 1
        assert recovery_lane.claims == {('user-fixture', 'in-recovery')}
        assert recovery_lane.calls.count(('invoice', 'in-recovery')) == 2
        assert recovery_lane.calls.count(('claim', 'user-fixture', 'in-recovery')) == 2

    asyncio.run(run())


def test_different_current_invoice_can_notify(recovery_lane):
    first = _recovery_event()
    second = _recovery_event()
    second['id'] = 'evt-recovery-push-next'
    second['data']['object']['latest_invoice'] = 'in-recovery-next'

    async def run():
        for event in (first, second):
            tasks = BackgroundTasks()
            await payment._handle_stripe_event(event, tasks)
            await tasks()

        assert len(recovery_lane.notifications) == 2
        assert recovery_lane.claims == {
            ('user-fixture', 'in-recovery'),
            ('user-fixture', 'in-recovery-next'),
        }

    asyncio.run(run())


def test_missing_current_invoice_id_notifies_zero_and_remains_retryable(recovery_lane):
    event = _recovery_event()
    event['data']['object']['latest_invoice'] = dict(recovery_lane.invoice)

    async def run():
        first_tasks = BackgroundTasks()
        with pytest.raises(ValueError, match='requires a current invoice id'):
            await payment._handle_stripe_event(event, first_tasks)
        await first_tasks()
        assert recovery_lane.calls == [('write', 'user-fixture')]
        assert recovery_lane.notifications == []
        assert recovery_lane.claims == set()

        event['data']['object']['latest_invoice']['id'] = 'in-recovery'
        retry_tasks = BackgroundTasks()
        await payment._handle_stripe_event(event, retry_tasks)
        await retry_tasks()
        assert len(recovery_lane.notifications) == 1
        assert recovery_lane.claims == {('user-fixture', 'in-recovery')}

    asyncio.run(run())


def test_claim_failure_notifies_zero_and_remains_retryable(recovery_lane):
    recovery_lane.claim_error = RuntimeError('fixture claim failure')

    async def run():
        first_tasks = BackgroundTasks()
        with pytest.raises(RuntimeError, match='fixture claim failure'):
            await payment._handle_stripe_event(_recovery_event(), first_tasks)
        await first_tasks()
        assert recovery_lane.notifications == []
        assert recovery_lane.claims == set()

        recovery_lane.claim_error = None
        retry_tasks = BackgroundTasks()
        await payment._handle_stripe_event(_recovery_event(), retry_tasks)
        await retry_tasks()
        assert len(recovery_lane.notifications) == 1
        assert recovery_lane.claims == {('user-fixture', 'in-recovery')}

    asyncio.run(run())


def test_duplicate_transition_delivery_is_suppressed_by_existing_ledger(recovery_lane, monkeypatch):
    event = _recovery_event()
    acknowledged = set()

    def claim(delivery, token):
        if delivery['id'] in acknowledged:
            return stripe_event_ledger.Claim('duplicate')
        return stripe_event_ledger.Claim('claimed', token)

    def finish(delivery, token, *, succeeded):
        if succeeded:
            acknowledged.add(delivery['id'])
        return False

    class Request:
        async def body(self):
            return b'{}'

    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    monkeypatch.setattr(stripe_webhook_ledger, 'webhook_ledger_enabled', lambda: True)
    monkeypatch.setattr(stripe_event_ledger, 'claim_event', claim)
    monkeypatch.setattr(stripe_event_ledger, 'finish_event', finish)
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *args: event)

    async def run():
        first_tasks = BackgroundTasks()
        assert await payment.stripe_webhook(Request(), 'fixture-signature', first_tasks) == {'status': 'success'}
        await first_tasks()
        second_tasks = BackgroundTasks()
        assert await payment.stripe_webhook(Request(), 'fixture-signature', second_tasks) == {'status': 'success'}
        await second_tasks()
        assert len(recovery_lane.notifications) == 1
        assert recovery_lane.claims == {('user-fixture', 'in-recovery')}
        assert recovery_lane.calls.count(('claim', 'user-fixture', 'in-recovery')) == 1
        assert recovery_lane.calls.count(('write', 'user-fixture')) == 1

    asyncio.run(run())


def _trial_decline_event(event_id='evt-trial-decline'):
    event = _recovery_event(previous_status='trialing')
    event['id'] = event_id
    subscription = event['data']['object']
    subscription['trial_end'] = subscription['current_period_start']
    subscription['trial_start'] = subscription['start_date'] = subscription['trial_end'] - 7 * 86400
    return event


@pytest.fixture
def trial_lane(recovery_lane, monkeypatch):
    recovery_lane.invoice['next_payment_attempt'] = 1758900000
    recovery_lane.time_zone = 'America/Los_Angeles'
    recovery_lane.hour = 14

    def time_zone(uid):
        recovery_lane.calls.append(('time_zone', uid))
        return recovery_lane.time_zone

    monkeypatch.setattr(payment.notification_db, 'get_user_time_zone', time_zone)
    monkeypatch.setattr(
        payment.payment_recovery_push, 'local_hour', lambda zone, now=None: recovery_lane.hour if zone else None
    )
    return recovery_lane


TRIAL_PUSH = {
    'uid': 'user-fixture',
    'title': 'Your card was declined',
    'body': 'Your Omi plan did not start. Update your card to turn it on.',
    'data': {'type': 'payment_issue', 'navigate_to': '/conversations'},
}


@pytest.mark.parametrize('mode', [None, 'off', 'yes', 'ON!', ''])
def test_trial_decline_push_is_off_by_default_and_for_unreadable_values(trial_lane, monkeypatch, mode):
    if mode is not None:
        monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', mode)

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()
        # The renewal switch (default on) still reads the invoice; nothing is claimed or sent.
        assert trial_lane.calls == [('write', 'user-fixture'), ('invoice', 'in-recovery')]
        assert trial_lane.notifications == []

    asyncio.run(run())


def test_trial_decline_stamps_grace_even_with_both_pushes_off(trial_lane, monkeypatch):
    monkeypatch.setenv('PAYMENT_RECOVERY_NOTIFICATION_ENABLED', 'off')

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()
        assert trial_lane.calls == [('write', 'user-fixture'), ('invoice', 'in-recovery')]
        assert trial_lane.graces == [('user-fixture', 'in-recovery', 1758700800)]
        assert trial_lane.notifications == []

    asyncio.run(run())


def test_trial_decline_dry_run_claims_and_sends_nothing(trial_lane, monkeypatch, caplog):
    trial_lane.invoice['payment_intent'] = {'status': 'requires_action'}
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'dry_run')

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()
        assert trial_lane.calls == [
            ('write', 'user-fixture'),
            ('invoice', 'in-recovery'),
            ('time_zone', 'user-fixture'),
        ]
        assert trial_lane.claims == set()
        assert trial_lane.notifications == []

    with caplog.at_level('INFO', logger=payment.logger.name):
        asyncio.run(run())
    assert (
        'trial decline push skipped mode=dry_run quiet=False uid=user-fixture invoice=in-recovery local_hour=14'
        in caplog.text
    )


@pytest.mark.parametrize('hour', [22, 23, 0, 7])
def test_trial_decline_push_in_quiet_hours_claims_nothing_and_a_later_trigger_still_sends(
    trial_lane, monkeypatch, caplog, hour
):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    trial_lane.hour = hour

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()
        assert trial_lane.claims == set()
        assert trial_lane.notifications == []

        # The same invoice, delivered again after 08:00: it still sends once.
        trial_lane.hour = 9
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event('evt-trial-decline-redelivered'), tasks)
        await tasks()
        assert trial_lane.notifications == [TRIAL_PUSH]

    with caplog.at_level('INFO', logger=payment.logger.name):
        asyncio.run(run())
    assert f'trial decline push skipped mode=on quiet=True uid=user-fixture invoice=in-recovery local_hour={hour}' in (
        caplog.text
    )


def test_trial_decline_push_with_no_stored_time_zone_is_treated_as_quiet(trial_lane, monkeypatch):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    trial_lane.time_zone = None

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()
        assert trial_lane.claims == set()
        assert trial_lane.notifications == []

    asyncio.run(run())


@pytest.mark.parametrize('mode', ['on', 'dry_run'])
def test_trial_decline_time_zone_read_failure_is_acknowledged(trial_lane, monkeypatch, mode):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', mode)
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'false')
    event = _trial_decline_event()
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *args: event)
    read_zone = Mock(side_effect=TimeoutError('Firestore time-zone read timed out'))
    monkeypatch.setattr(payment.notification_db, 'get_user_time_zone', read_zone)
    fallback = Mock()
    monkeypatch.setattr(payment, 'record_fallback', fallback)

    app = FastAPI()
    app.include_router(payment.router)
    with TestClient(app) as client:
        response = client.post('/v1/stripe/webhook', json={}, headers={'Stripe-Signature': 'fixture-signature'})

    assert response.status_code == 200
    assert response.json()['status'] == 'success'
    read_zone.assert_called_once_with('user-fixture')
    assert ('write', 'user-fixture') in trial_lane.calls
    assert trial_lane.markers == [('user-fixture', 'in-recovery', event['created'], mode)]
    assert trial_lane.claims == set()
    assert trial_lane.notifications == []
    fallback.assert_called_once_with(
        component='webhook',
        from_mode='trial_decline_time_zone',
        to_mode='quiet_hours',
        reason='unavailable',
        outcome='degraded',
        log=payment.logger,
    )


def test_renewal_push_reads_no_time_zone_and_ignores_quiet_hours(trial_lane, monkeypatch):
    trial_lane.hour = 23

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_recovery_event(), tasks)
        await tasks()
        assert ('time_zone', 'user-fixture') not in trial_lane.calls
        assert [n['title'] for n in trial_lane.notifications] == ['Payment declined']

    asyncio.run(run())


@pytest.mark.parametrize('renewal_switch', [None, 'off'])
def test_trial_decline_push_on_sends_once_per_invoice_with_its_own_copy(trial_lane, monkeypatch, renewal_switch):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    if renewal_switch:
        monkeypatch.setenv('PAYMENT_RECOVERY_NOTIFICATION_ENABLED', renewal_switch)

    async def run():
        for event_id in ('evt-trial-decline', 'evt-trial-decline-retry'):
            tasks = BackgroundTasks()
            await payment._handle_stripe_event(_trial_decline_event(event_id), tasks)
            await tasks()
        assert trial_lane.notifications == [TRIAL_PUSH]
        assert trial_lane.claims == {('user-fixture', 'in-recovery')}

    asyncio.run(run())


def test_trial_decline_push_uses_the_renewal_kind_source_and_dispatcher(trial_lane, monkeypatch):
    """Same NotificationKind, source and dispatcher as the renewal push, so the same delivery rules apply."""
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    intents = []
    monkeypatch.setattr(payment, 'dispatch_notification', intents.append)

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()

    asyncio.run(run())
    assert [(i.kind, i.source, i.policy) for i in intents] == [
        (
            notification_dispatch.NotificationKind.PAYMENT_RECOVERY,
            'stripe_subscription_recovery',
            notification_dispatch.NotificationPolicy.DIRECT,
        )
    ]


def test_trial_decline_push_respects_the_account_deletion_block(monkeypatch):
    """The dispatcher's only per-user suppression applies to this push exactly as to the renewal push."""
    sent = []
    dispatcher = notification_dispatch.NotificationDispatcher(
        deletion_blocks=lambda uid: True, sync_delivery=lambda *args: sent.append(args) or 1
    )
    intent = notification_dispatch.NotificationIntent(
        user_id='user-fixture',
        title=TRIAL_PUSH['title'],
        body=TRIAL_PUSH['body'],
        source='stripe_subscription_recovery',
        kind=notification_dispatch.NotificationKind.PAYMENT_RECOVERY,
        data=TRIAL_PUSH['data'],
    )

    assert dispatcher.dispatch(intent).status == notification_dispatch.NotificationDispatchStatus.SUPPRESSED
    assert sent == []


@pytest.mark.parametrize('hour, sent', [(14, True), (23, False)])
def test_trial_decline_push_acts_before_stripe_dates_the_first_retry(trial_lane, monkeypatch, hour, sent):
    # Real order: the past_due subscription event lands while the invoice is at attempt 1 with no
    # retry date; Stripe sets next_payment_attempt in a later invoice.updated that re-triggers nothing.
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    trial_lane.invoice.update(attempt_count=1, collection_method='charge_automatically', next_payment_attempt=None)
    trial_lane.hour = hour
    pending = []
    monkeypatch.setattr(payment.trial_decline_store, 'add_pending', lambda *args: pending.append(args[:2]))

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()
        if sent:
            assert trial_lane.notifications == [TRIAL_PUSH]
            assert pending == []
        else:
            assert trial_lane.notifications == []
            assert pending == [('user-fixture', 'in-recovery')]

    asyncio.run(run())


@pytest.mark.parametrize('status, next_attempt', [('past_due', None), ('unpaid', 1758900000)])
def test_trial_decline_push_requires_past_due_with_a_retry(trial_lane, monkeypatch, status, next_attempt):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    trial_lane.invoice['next_payment_attempt'] = next_attempt
    event = _trial_decline_event()
    event['data']['object']['status'] = status

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(event, tasks)
        await tasks()
        assert trial_lane.claims == set()
        assert trial_lane.notifications == []

    asyncio.run(run())


def test_renewal_push_is_unchanged_when_the_trial_push_is_on(recovery_lane, monkeypatch):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_recovery_event(), tasks)
        await tasks()
        assert [n['title'] for n in recovery_lane.notifications] == ['Payment declined']

    asyncio.run(run())


@pytest.mark.parametrize('mode', ['on', 'dry_run'])
@pytest.mark.parametrize('hour', [22, 3, 7])
def test_a_quiet_skip_leaves_one_pending_marker_with_uid_invoice_and_event_time_only(
    trial_lane, monkeypatch, mode, hour
):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', mode)
    trial_lane.hour = hour

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()

    asyncio.run(run())
    assert trial_lane.markers == [('user-fixture', 'in-recovery', 1758700800, mode)]
    assert trial_lane.claims == set() and trial_lane.notifications == []


@pytest.mark.parametrize('mode', ['on', 'dry_run'])
@pytest.mark.parametrize('hour', [8, 14, 21])
def test_a_daytime_trial_decline_leaves_no_marker(trial_lane, monkeypatch, mode, hour):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', mode)
    trial_lane.hour = hour

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()

    asyncio.run(run())
    assert trial_lane.markers == []
    assert trial_lane.notifications == ([TRIAL_PUSH] if mode == 'on' else [])


@pytest.mark.parametrize('mode', [None, 'off', 'yes'])
def test_trial_decline_switch_off_writes_no_marker_and_no_owner_state_when_nothing_waits(trial_lane, monkeypatch, mode):
    if mode is not None:
        monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', mode)
    trial_lane.hour = 23

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await payment._handle_stripe_event(_recovery_event(status='unpaid', previous_status='past_due'), tasks)
        await tasks()

    asyncio.run(run())
    assert trial_lane.markers == [] and trial_lane.owner_states == []
    assert trial_lane.pending_reads == 2  # one EXISTS per event, nothing else


def test_a_night_renewal_decline_leaves_no_marker(trial_lane, monkeypatch):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    trial_lane.hour = 23

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(_recovery_event(), tasks)
        await tasks()

    asyncio.run(run())
    assert trial_lane.markers == []
    assert [n['title'] for n in trial_lane.notifications] == ['Payment declined']


@pytest.mark.parametrize('mode', ['on', 'dry_run'])
def test_every_subscription_event_records_the_owners_newest_status_and_invoice(trial_lane, monkeypatch, mode):
    """The job checks this, not Stripe: each later event replaces the state, a new invoice included."""
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', mode)
    trial_lane.hour = 23
    unpaid = _recovery_event(status='unpaid', previous_status='past_due')
    unpaid['created'] += 60
    expanded = _recovery_event(status='past_due', previous_status='unpaid')
    expanded['created'] += 120
    expanded['data']['object']['latest_invoice'] = {'id': 'in-next'}

    async def run():
        for event in (_trial_decline_event(), unpaid, expanded):
            tasks = BackgroundTasks()
            await payment._handle_stripe_event(event, tasks)
            await tasks()

    asyncio.run(run())
    assert trial_lane.owner_states == [
        ('user-fixture', 1758700800, 'past_due', False, None, 'in-recovery'),
        ('user-fixture', 1758700860, 'unpaid', False, None, 'in-recovery'),
        ('user-fixture', 1758700920, 'past_due', False, None, 'in-next'),
    ]
    assert trial_lane.markers == [('user-fixture', 'in-recovery', 1758700800, mode)]
    # The owner state is recorded before the marker, so the job never finds a marker without it.
    assert trial_lane.trial_writes == ['state', 'marker', 'state', 'state']
    assert trial_lane.pending_reads == 0


@pytest.mark.parametrize(
    'fields, recorded',
    [
        ({'cancel_at_period_end': True}, (True, None)),
        ({'cancel_at': 1761292800}, (True, None)),
        ({'latest_invoice': {'id': 'in-recovery', 'next_payment_attempt': None}}, (False, False)),
        ({'latest_invoice': {'id': 'in-recovery', 'next_payment_attempt': 1758900000}}, (False, True)),
    ],
)
def test_the_owner_state_records_a_scheduled_cancel_and_a_known_retry(trial_lane, monkeypatch, fields, recorded):
    """The app's cancel keeps past_due and sets cancel_at_period_end; the Home row then shows nothing."""
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    event = _recovery_event(status='past_due', previous_status='past_due')
    event['data']['object'].update(fields)

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(event, tasks)
        await tasks()

    asyncio.run(run())
    assert [state[3:5] for state in trial_lane.owner_states] == [recorded]
    assert [state[2] for state in trial_lane.owner_states] == ['past_due']


def test_switch_off_still_records_while_markers_written_before_it_wait(trial_lane, monkeypatch):
    """A cancel in the off window must reach the state, or a marker from before could send."""
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'off')
    trial_lane.pending_exists = True
    event = _recovery_event(status='past_due', previous_status='past_due')
    event['data']['object']['cancel_at_period_end'] = True

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(event, tasks)
        await tasks()

    asyncio.run(run())
    assert [state[2:5] for state in trial_lane.owner_states] == [('past_due', True, None)]
    assert trial_lane.markers == []


@pytest.mark.parametrize('rule_active, waiting, recorded', [(True, True, 1), (True, False, 0), (False, True, 0)])
def test_switch_off_records_while_an_automatic_move_push_waits(trial_lane, monkeypatch, rule_active, waiting, recorded):
    """Test yearly-decline-step-down: its 10:00 pass checks the same state. No rule, no extra read."""
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'off')
    reads = []
    monkeypatch.setattr(payment.auto_monthly_runner, 'rule_active', lambda: rule_active)
    monkeypatch.setattr(payment.auto_monthly_store, 'pushes_exist', lambda: reads.append(1) or waiting)
    event = _recovery_event(status='past_due', previous_status='past_due')

    async def run():
        tasks = BackgroundTasks()
        await payment._handle_stripe_event(event, tasks)
        await tasks()

    asyncio.run(run())
    assert len(trial_lane.owner_states) == recorded
    assert len(reads) == (1 if rule_active else 0)


def test_switch_off_with_redis_down_does_not_fail_the_webhook(trial_lane, monkeypatch, caplog):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'off')
    trial_lane.pending_exists = ConnectionError('redis down')

    fallbacks = []
    monkeypatch.setattr(payment, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))

    async def run():
        tasks = BackgroundTasks()
        result = await payment._handle_stripe_event(_trial_decline_event(), tasks)
        await tasks()
        return result

    with caplog.at_level('WARNING', logger=payment.logger.name):
        assert asyncio.run(run()) == {'status': 'success'}
    assert 'trial decline owner state skipped mode=off error_type=ConnectionError' in caplog.text
    assert [(f['component'], f['to_mode'], f['reason'], f['outcome']) for f in fallbacks] == [
        ('webhook', 'skip_state_write', 'unavailable', 'degraded')
    ]


@pytest.mark.parametrize('background', [False, True])
@pytest.mark.parametrize('failed', [False, True])
def test_recovery_releases_claim_only_on_failed_dispatch(recovery_lane, monkeypatch, background, failed):
    status = notification_dispatch.NotificationDispatchStatus
    outcome = notification_dispatch.NotificationDispatchOutcome(
        status.FAILED if failed else status.DISPATCHED, delivered=0
    )

    async def send(intent):
        return outcome

    monkeypatch.setattr(payment, 'dispatch_notification_async', send)
    monkeypatch.setattr(payment, 'dispatch_notification', lambda intent: outcome)
    monkeypatch.setattr(payment, 'release_payment_recovery_notification', lambda *key: recovery_lane.claims.remove(key))

    async def deliver():
        tasks = BackgroundTasks() if background else None
        assert await payment._handle_stripe_event(_recovery_event(), tasks) == {'status': 'success'}
        if tasks is not None:
            await tasks()

    asyncio.run(deliver())
    assert recovery_lane.claims == (set() if failed else {('user-fixture', 'in-recovery')})


def test_release_deletes_only_the_claimed_billing_keys(monkeypatch):
    deleted = []
    monkeypatch.setattr(redis_db, 'r', SimpleNamespace(delete=deleted.append))
    redis_db.release_payment_recovery_notification('u', 'inv')
    redis_db.release_trial_ending_notification('u', 'sub', 123)
    assert deleted == ['users:u:payment_recovery_notification:inv', 'users:u:trial_ending_notification:sub:123']
