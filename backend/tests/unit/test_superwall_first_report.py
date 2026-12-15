"""The first report to Superwall waits for the SDK's transaction id.

Webhook: with a queue bound, an ``initial_purchase`` without the id is left to one named Cloud
Task instead of being sent. Task: it builds the report from Stripe as it is then and is the only
sender. App: ``POST /v1/payments/superwall-transaction`` writes the id to the caller's own newest
Superwall-sold subscription while that report is still waiting, and runs the task at once.
"""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from google.api_core.exceptions import DeadlineExceeded, PermissionDenied
from pydantic import ValidationError

import routers.superwall as routes
from routers.superwall import SuperwallTransactionRequest
from utils import superwall_revenue as sw

UID = 'uid_fixture'
OTHER_UID = 'uid_somebody_else'
SUB = 'sub_fixture'
MONTHLY = 'price_fixture_pro_monthly'
CTID = '9f2c1d3e-4b5a-4c6d-8e7f-0a1b2c3d4e5f'
OTHER_CTID = '00000000-1111-4222-8333-444444444444'
QUEUE = 'superwall-first-report'
HANDLER = 'https://api.example.test/v2/internal/superwall/first-report'
NOW = 1765238460
CREATED = NOW - 20
TASK = 'superwall-first-sub_fixture'


def _metadata(uid=UID, marked=True, ctid=None):
    metadata = {'sub_type': 'unlimited', 'uid': uid}
    if marked:
        metadata['superwall'] = '1'
    if ctid:
        metadata['superwall_custom_transaction_id'] = ctid
    return metadata


def _subscription(sub_id=SUB, created=CREATED, **metadata):
    return {
        'id': sub_id,
        'object': 'subscription',
        'status': 'trialing',
        'created': created,
        'metadata': _metadata(**metadata),
        'current_period_start': created,
        'current_period_end': created + 7 * 86400,
        'trial_start': created,
        'trial_end': created + 7 * 86400,
        'items': {'data': [{'price': {'id': MONTHLY, 'recurring': {'interval': 'month', 'interval_count': 1}}}]},
    }


def _invoice_paid(subscription):
    start, end = subscription['current_period_start'], subscription['current_period_end']
    invoice = {
        'id': 'in_fixture_1',
        'object': 'invoice',
        'billing_reason': 'subscription_create',
        'currency': 'usd',
        'subscription': subscription['id'],
        # Stripe copies the metadata when the invoice is made: the id written later is not in it.
        'subscription_details': {'metadata': _metadata()},
        'total': 0,
        'total_excluding_tax': 0,
        'lines': {'data': [{'amount': 0, 'period': {'start': start, 'end': end}, 'price': {'id': MONTHLY}}]},
    }
    return {
        'id': 'evt_fixture',
        'type': 'invoice.paid',
        'created': CREATED + 2,
        'livemode': False,
        'data': {'object': invoice},
    }


class _Stripe:
    """What Stripe holds: one or more subscriptions, the paid event, and the writes made to it."""

    def __init__(self, *subscriptions):
        self.subscriptions = {s['id']: s for s in subscriptions}
        self.event = _invoice_paid(subscriptions[0])
        self.writes = []
        self.session = {'id': 'cs_test_fixture', 'subscription': SUB, 'metadata': {'uid': UID}}
        self.fail = None

    def _object(self, value):
        return SimpleNamespace(to_dict_recursive=lambda: value)

    def retrieve_subscription(self, sub_id):
        if self.fail:
            raise self.fail
        return self._object(self.subscriptions[sub_id])

    def list_subscriptions(self, **params):
        assert params['customer'] == 'cus_fixture'
        return SimpleNamespace(data=[self._object(s) for s in self.subscriptions.values()])

    def modify_subscription(self, sub_id, **params):
        self.writes.append((sub_id, params))
        self.subscriptions[sub_id]['metadata'].update(params['metadata'])

    def retrieve_event(self, event_id):
        assert event_id == 'evt_fixture'
        return self._object(self.event)

    def retrieve_session(self, session_id):
        if session_id != self.session['id']:
            raise sw.stripe.InvalidRequestError('No such checkout.session', 'id')
        return self._object(self.session)


@pytest.fixture
def world(monkeypatch):
    """A configured reporter with the queue bound; Stripe, Cloud Tasks, Superwall and the clock faked."""
    monkeypatch.setenv(sw.API_KEY_ENV, 'test-key-not-real')
    monkeypatch.delenv(sw.ENABLED_ENV, raising=False)
    monkeypatch.setenv(sw.HOLD_QUEUE_ENV, QUEUE)
    monkeypatch.setenv(sw.HOLD_HANDLER_URL_ENV, HANDLER)
    monkeypatch.delenv(sw.HOLD_SECONDS_ENV, raising=False)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', MONTHLY)
    stripe_state = _Stripe(_subscription())
    state = SimpleNamespace(
        stripe=stripe_state, scheduled=[], released=[], sent=[], counts=[], fallbacks=[], post=None, enqueue=None
    )

    def enqueue(queue, url, task_id, payload, **options):
        if state.enqueue:
            raise state.enqueue
        state.scheduled.append((queue, url, task_id, payload, options))
        return True

    def run_now(queue, task_id):
        state.released.append((queue, task_id))
        return True

    async def post(events):
        if state.post:
            raise state.post
        state.sent.append(events)
        return {'accepted': len(events), 'rejected': 0}

    monkeypatch.setattr(sw.cloud_tasks, 'enqueue_named_task', enqueue)
    monkeypatch.setattr(sw.cloud_tasks, 'run_named_task_now', run_now)
    monkeypatch.setattr(sw, 'post_events', post)
    monkeypatch.setattr(sw, 'record_fallback', lambda **kw: state.fallbacks.append(kw))
    monkeypatch.setattr(sw, '_count', lambda outcome, n=1: state.counts.append(outcome))
    monkeypatch.setattr(sw, 'RETRY_DELAY_SECONDS', 0)
    monkeypatch.setattr(sw.time, 'time', lambda: NOW)
    monkeypatch.setattr(sw.stripe.Subscription, 'retrieve', stripe_state.retrieve_subscription)
    monkeypatch.setattr(sw.stripe.Subscription, 'list', stripe_state.list_subscriptions)
    monkeypatch.setattr(sw.stripe.Subscription, 'modify', stripe_state.modify_subscription)
    monkeypatch.setattr(sw.stripe.Event, 'retrieve', stripe_state.retrieve_event)
    monkeypatch.setattr(sw.stripe.checkout.Session, 'retrieve', stripe_state.retrieve_session)
    return state


def _attach(ctid=CTID, **found):
    found.setdefault('customer_id', 'cus_fixture')
    return sw.attach_custom_transaction(UID, ctid, **found)


# --- webhook: the first report waits ---------------------------------------------------------


def test_first_report_without_the_id_is_left_to_one_named_task(world):
    asyncio.run(sw.report_stripe_event(world.stripe.event))
    assert world.sent == []
    ((queue, url, task_id, payload, options),) = world.scheduled
    assert (queue, url, task_id) == (QUEUE, HANDLER, TASK)
    assert payload == {'stripe_event_id': 'evt_fixture'}
    assert options == {'audience': HANDLER, 'schedule_at': NOW + sw.DEFAULT_HOLD_SECONDS}
    assert world.counts == ['held'] and world.fallbacks == []


def test_first_report_goes_at_once_when_the_id_is_already_there(world):
    world.stripe.subscriptions[SUB]['metadata']['superwall_custom_transaction_id'] = CTID
    asyncio.run(sw.report_stripe_event(world.stripe.event))
    assert world.scheduled == []
    ((event,),) = world.sent
    assert event['type'] == 'initial_purchase' and event['custom_transaction_id'] == CTID


def test_nothing_waits_without_the_queue_binding(world, monkeypatch):
    monkeypatch.delenv(sw.HOLD_QUEUE_ENV)
    assert sw.hold_seconds() == 0
    asyncio.run(sw.report_stripe_event(world.stripe.event))
    assert world.scheduled == []
    ((event,),) = world.sent
    assert event['type'] == 'initial_purchase' and 'custom_transaction_id' not in event


def test_a_task_that_cannot_be_scheduled_sends_the_report_at_once(world):
    world.enqueue = PermissionDenied('queue rejected the call')
    asyncio.run(sw.report_stripe_event(world.stripe.event))
    assert len(world.sent) == 1
    assert world.counts == ['hold_unavailable', 'accepted', 'rejected']
    assert [(f['from_mode'], f['to_mode']) for f in world.fallbacks] == [
        ('superwall_first_report_wait', 'sent_without_wait')
    ]


def test_enqueue_timeout_after_creation_retries_same_task_and_only_task_sends(world, monkeypatch):
    names = []

    def enqueue(queue, url, task_id, payload, **options):
        names.append(task_id)
        if len(names) == 1:
            # The task exists, but its acknowledgement did not arrive.
            world.scheduled.append(payload)
            raise DeadlineExceeded('create response lost')
        return False  # enqueue_named_task found the existing name

    monkeypatch.setattr(sw.cloud_tasks, 'enqueue_named_task', enqueue)
    asyncio.run(sw.report_stripe_event(world.stripe.event))
    assert names == [TASK, TASK]
    assert world.sent == []
    assert _attach() == 'attached'
    (payload,) = world.scheduled
    assert asyncio.run(sw.send_held_first_report(payload['stripe_event_id'], 0)) == 'sent'
    ((event,),) = world.sent
    assert event['custom_transaction_id'] == CTID


def test_slow_create_acknowledgement_can_arrive_after_the_retry(world, monkeypatch):
    retry_seen = threading.Event()
    first_finished = threading.Event()
    names = []

    def enqueue(queue, url, task_id, payload, **options):
        names.append(task_id)
        if len(names) == 1:
            world.scheduled.append(payload)
            try:
                assert retry_seen.wait(3)
            finally:
                first_finished.set()
            return True
        retry_seen.set()
        return False  # the first call created it before timing out locally

    monkeypatch.setattr(sw, 'HOLD_ENQUEUE_SECONDS', 0.2)
    monkeypatch.setattr(sw.cloud_tasks, 'enqueue_named_task', enqueue)
    try:
        asyncio.run(sw.report_stripe_event(world.stripe.event))
        assert names == [TASK, TASK]
        assert first_finished.wait(1)
        assert world.sent == []
        assert world.counts == ['held']
    finally:
        retry_seen.set()


@pytest.mark.parametrize('retry_error', [TimeoutError(), PermissionDenied('retry refused')])
def test_uncertain_enqueue_never_falls_back_to_an_immediate_send(world, monkeypatch, retry_error):
    names = []

    def enqueue(queue, url, task_id, payload, **options):
        names.append(task_id)
        raise TimeoutError() if len(names) == 1 else retry_error

    monkeypatch.setattr(sw.cloud_tasks, 'enqueue_named_task', enqueue)
    asyncio.run(sw.report_stripe_event(world.stripe.event))
    assert names == [TASK, TASK]
    assert world.sent == []
    assert world.counts == ['report_error']
    assert world.fallbacks[0]['to_mode'] == 'not_reported'


def test_only_the_first_report_waits(world):
    cancel = {
        'id': 'evt_cancel',
        'type': 'customer.subscription.updated',
        'created': NOW,
        'livemode': False,
        'data': {
            'object': _subscription() | {'cancel_at_period_end': True},
            'previous_attributes': {'cancel_at_period_end': False},
        },
    }
    asyncio.run(sw.report_stripe_event(cancel))
    assert world.scheduled == []
    assert [e['type'] for e in world.sent[0]] == ['cancellation']


@pytest.mark.parametrize('value,seconds', [('', 300), ('45', 45), ('0', 0), ('99999', 900), ('-5', 0), ('soon', 300)])
def test_the_wait_is_bounded_by_the_window_the_app_has(world, monkeypatch, value, seconds):
    monkeypatch.setenv(sw.HOLD_SECONDS_ENV, value)
    assert sw.hold_seconds() == seconds


# --- the task: the only sender of a held report -----------------------------------------------


def test_task_sends_the_report_with_the_id_the_app_handed_over(world):
    assert _attach() == 'attached'
    assert asyncio.run(sw.send_held_first_report('evt_fixture', 0)) == 'sent'
    ((event,),) = world.sent
    assert event['event_id'] == 'evt_fixture:initial_purchase'
    assert event['custom_transaction_id'] == CTID
    assert event['period_type'] == 'trial' and event['price'] == {'amount': '0', 'currency': 'USD'}


def test_task_sends_the_report_without_the_id_when_it_never_came(world):
    assert asyncio.run(sw.send_held_first_report('evt_fixture', 0)) == 'sent'
    ((event,),) = world.sent
    assert event['type'] == 'initial_purchase' and 'custom_transaction_id' not in event
    assert world.scheduled == []  # the task never schedules itself again


def test_task_asks_for_redelivery_while_superwall_is_down_then_gives_up(world):
    world.post = sw._Retryable('provider_5xx')
    with pytest.raises(sw.HeldReportRetry):
        asyncio.run(sw.send_held_first_report('evt_fixture', 0))
    assert world.fallbacks == []
    last = sw.HELD_REPORT_ATTEMPTS - 1
    assert asyncio.run(sw.send_held_first_report('evt_fixture', last)) == 'send_failed'
    assert [f['reason'] for f in world.fallbacks] == ['provider_5xx']
    assert world.counts[-1] == 'send_failed'


def test_task_asks_for_redelivery_when_stripe_cannot_be_read(world):
    world.stripe.fail = RuntimeError('stripe down')
    with pytest.raises(sw.HeldReportRetry):
        asyncio.run(sw.send_held_first_report('evt_fixture', 0))
    assert world.sent == []


def test_task_does_not_retry_a_request_superwall_refuses(world):
    world.post = ValueError('http_error')
    assert asyncio.run(sw.send_held_first_report('evt_fixture', 0)) == 'send_failed'


def test_task_sends_nothing_once_reporting_is_switched_off(world, monkeypatch):
    monkeypatch.setenv(sw.ENABLED_ENV, 'false')
    assert asyncio.run(sw.send_held_first_report('evt_fixture', 0)) == 'off'
    assert world.sent == []


# --- the app hands the id over --------------------------------------------------------------


def test_id_is_written_once_and_the_waiting_report_is_released(world):
    assert _attach() == 'attached'
    assert world.stripe.writes == [(SUB, {'metadata': {'superwall_custom_transaction_id': CTID}})]
    assert world.released == [(QUEUE, TASK)]


def test_same_id_again_changes_nothing(world):
    assert _attach() == 'attached'
    assert _attach(CTID.upper()) == 'already_attached'
    assert len(world.stripe.writes) == 1
    assert world.released == [(QUEUE, TASK)] * 2


def test_another_id_never_replaces_the_first(world):
    assert _attach() == 'attached'
    assert _attach(OTHER_CTID) == 'conflict'
    assert len(world.stripe.writes) == 1
    assert world.stripe.subscriptions[SUB]['metadata']['superwall_custom_transaction_id'] == CTID


def test_id_is_refused_once_the_waiting_report_may_have_gone(world):
    world.stripe.subscriptions[SUB]['created'] = NOW - 290
    assert _attach() == 'too_late'
    assert world.stripe.writes == [] and world.released == []
    world.stripe.subscriptions[SUB]['created'] = NOW - 289
    assert _attach() == 'attached'
    assert world.released == [(QUEUE, TASK)]


def test_id_is_refused_when_nothing_waits(world, monkeypatch):
    monkeypatch.delenv(sw.HOLD_QUEUE_ENV)
    assert _attach() == 'too_late'
    assert world.stripe.writes == [] and world.released == []


def test_an_older_subscription_is_never_touched(world, monkeypatch):
    monkeypatch.setenv(sw.HOLD_SECONDS_ENV, '900')
    world.stripe.subscriptions[SUB]['created'] = NOW - sw.ATTACH_WINDOW_SECONDS - 1
    assert _attach() == 'too_late'
    assert world.stripe.writes == []


def test_the_newest_of_the_callers_marked_subscriptions_is_the_one(world):
    world.stripe.subscriptions['sub_old'] = _subscription('sub_old', created=CREATED - 86400)
    world.stripe.subscriptions['sub_unmarked'] = _subscription('sub_unmarked', created=NOW - 1, marked=False)
    assert _attach() == 'attached'
    assert [sub_id for sub_id, _ in world.stripe.writes] == [SUB]


@pytest.mark.parametrize('metadata', [{'uid': OTHER_UID}, {'marked': False}])
def test_somebody_elses_or_an_unmarked_subscription_is_never_touched(world, metadata):
    world.stripe.subscriptions[SUB]['metadata'] = _metadata(**metadata)
    assert _attach() == 'no_subscription'
    assert _attach(customer_id=None, subscription_id=SUB) == 'no_subscription'
    assert _attach(customer_id=None, session_id='cs_test_fixture') == 'no_subscription'
    assert world.stripe.writes == [] and world.released == []


def test_checkout_session_finds_the_subscription_before_the_account_knows_it(world):
    assert _attach(customer_id=None, session_id='cs_test_fixture') == 'attached'
    assert [sub_id for sub_id, _ in world.stripe.writes] == [SUB]


def test_a_checkout_session_of_another_account_is_ignored(world):
    world.stripe.session['metadata'] = {'uid': OTHER_UID}
    assert _attach(customer_id=None, session_id='cs_test_fixture') == 'no_subscription'
    assert _attach(customer_id=None, session_id='cs_unknown') == 'no_subscription'
    assert _attach(customer_id=None, session_id='not a session id') == 'no_subscription'


def test_stored_subscription_id_is_the_last_resort(world):
    assert _attach(customer_id=None, subscription_id='pi_one_time') == 'no_subscription'
    assert _attach(customer_id=None) == 'no_subscription'
    assert _attach(customer_id=None, subscription_id=SUB) == 'attached'


def test_a_report_that_cannot_be_released_still_keeps_the_id(world, monkeypatch):
    def broken(queue, task_id):
        raise RuntimeError('cloud tasks down')

    monkeypatch.setattr(sw.cloud_tasks, 'run_named_task_now', broken)
    assert _attach() == 'attached'
    assert len(world.stripe.writes) == 1


def test_nothing_is_read_or_written_when_reporting_is_off(world, monkeypatch):
    monkeypatch.delenv(sw.API_KEY_ENV)
    assert _attach() == 'off'
    assert world.stripe.writes == []


# --- the two routes -------------------------------------------------------------------------


@pytest.mark.parametrize('junk', ['', 'not-a-uuid', CTID + 'a', CTID.replace('-', ''), f' {CTID}', 42, None, ['x']])
def test_anything_but_a_uuid_is_refused(junk):
    with pytest.raises(ValidationError):
        SuperwallTransactionRequest(custom_transaction_id=junk)
    with pytest.raises(ValidationError):
        SuperwallTransactionRequest()


def _post_transaction(**fields):
    stored = SimpleNamespace(stripe_subscription_id=SUB)
    with (
        patch.object(routes.users_db, 'get_existing_user_subscription', return_value=stored),
        patch.object(routes.users_db, 'get_stripe_customer_id', return_value='cus_fixture'),
    ):
        request = SuperwallTransactionRequest(custom_transaction_id=CTID, **fields)
        return routes.attach_superwall_transaction(request, uid=UID).status


def test_endpoint_attaches_for_the_signed_in_account(world):
    assert _post_transaction() == 'attached'
    assert _post_transaction() == 'already_attached'
    assert world.stripe.writes == [(SUB, {'metadata': {'superwall_custom_transaction_id': CTID}})]


def test_endpoint_reads_nothing_when_reporting_is_off(world, monkeypatch):
    monkeypatch.delenv(sw.API_KEY_ENV)
    with patch.object(routes.users_db, 'get_existing_user_subscription', side_effect=AssertionError('no read')):
        request = SuperwallTransactionRequest(custom_transaction_id=CTID)
        assert routes.attach_superwall_transaction(request, uid=UID).status == 'off'


def test_endpoint_answers_503_when_stripe_fails(world):
    world.stripe.fail = RuntimeError('stripe down')
    with pytest.raises(HTTPException) as refused:
        _post_transaction(session_id='cs_test_fixture')
    assert refused.value.status_code == 503


def test_task_route_sends_and_reports_the_outcome(world):
    body = {'stripe_event_id': 'evt_fixture'}
    assert asyncio.run(routes.superwall_first_report_task(body, attempt=0)) == {'status': 'sent'}
    assert len(world.sent) == 1


def test_task_route_answers_503_so_cloud_tasks_delivers_again(world):
    world.post = sw._Retryable('timeout')
    with pytest.raises(HTTPException) as retry:
        asyncio.run(routes.superwall_first_report_task({'stripe_event_id': 'evt_fixture'}, attempt=0))
    assert retry.value.status_code == 503


@pytest.mark.parametrize('body', [{}, {'stripe_event_id': 42}, {'stripe_event_id': 'sub_fixture'}])
def test_task_route_drops_a_payload_it_cannot_use(world, body):
    assert asyncio.run(routes.superwall_first_report_task(body, attempt=0)) == {'status': 'malformed'}
    assert world.sent == []


def test_task_route_is_closed_unless_this_service_is_its_target(world, monkeypatch):
    request = SimpleNamespace(headers={'authorization': 'Bearer anything'})
    monkeypatch.delenv(sw.HOLD_HANDLER_URL_ENV)
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@example.test')
    with pytest.raises(HTTPException) as closed:
        sw.verify_held_report_task(request)
    assert closed.value.status_code == 403
    monkeypatch.setenv(sw.HOLD_HANDLER_URL_ENV, HANDLER)
    with pytest.raises(HTTPException) as bad_token:
        sw.verify_held_report_task(request)
    assert bad_token.value.status_code == 403
