"""A cancelled plan is never charged for a period its owner refused, and never loses a period that is paid.

The cancel routes and the webhook run for real against a small Stripe stand-in.
"""

import asyncio
import os
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable  # noqa: E402

from config import prepaid_year  # noqa: E402
from database import stripe_checkout  # noqa: E402
from database.firestore_read_scope import budget_firestore_rpc  # noqa: E402
from routers import payment, retention_offer  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore  # noqa: E402
from utils import billing_reads, monthly_switch, storefront_copy, unpaid_cancellation  # noqa: E402
from utils.other.list_budget import ListReadBudget  # noqa: E402
from utils.retention_offer import RetentionOffer  # noqa: E402

DAY = 86400
START = int(time.time()) - 600
END = START + 30 * DAY
SWITCH = ('ops_kill_switches', 'unpaid_cancellation')
READ_SWITCH = unpaid_cancellation.enabled
RESPONSE_NOW = ('eligible', 'percent_off', 'duration_months', 'regular_amount', 'discounted_amount', 'currency')
ENDS_TODAY = (
    "This period isn't paid, so your plan ends today and you won't be charged for it. You'll be moved to the Free plan."
)


def just_now(moment):
    return START + 600 <= moment <= time.time()


def gone(message='Finalized invoices can not be updated'):
    return stripe.InvalidRequestError(message, param=None, http_status=400)


def bill(invoice_id, status='draft', amount=2999, start=START, end=END, **fields):
    return {
        'id': invoice_id,
        'status': status,
        'auto_advance': status in ('draft', 'open'),
        'amount_remaining': 0 if status == 'paid' else amount,
        'amount_paid': amount if status == 'paid' else 0,
        'total': amount,
        'lines': {'data': [{'type': 'subscription', 'proration': False, 'period': {'start': start, 'end': end}}]},
        **fields,
    }


class Stripe:
    def __init__(self, monkeypatch):
        self.sub = {
            'id': 'sub_1',
            'status': 'active',
            'customer': 'cus_1',
            'metadata': {'uid': 'user-1'},
            'current_period_start': START,
            'current_period_end': END,
            'cancel_at_period_end': False,
            'collection_method': 'charge_automatically',
            'items': {'data': [{'price': {'id': 'price_1'}}]},
        }
        self.bills = {}
        self.writes = []
        self.fail = {}  # method name -> errors for its next calls
        self.during_stop = None  # what else happens at Stripe while collection is switched off
        self.during_end = None  # and while the plan is ended
        self.reads = 0  # how often the invoices were listed
        self.answer = None  # an event: Stripe answers only after it
        self.schedule = None  # what is attached to the plan
        calls = {
            stripe.Subscription: ('plan', 'retrieve', 'modify', 'cancel'),
            stripe.Invoice: ('bill', 'list', 'modify', 'retrieve', 'void_invoice'),
            stripe.SubscriptionSchedule: ('schedule', 'retrieve'),
        }
        for kind, (suffix, *names) in calls.items():
            for name in names:
                monkeypatch.setattr(kind, name, getattr(self, f'{name}_{suffix}'))
        for target, name, value in ((billing_reads, '_stripe_client', self.timed_client), (stripe, 'api_key', 'sk_x')):
            monkeypatch.setattr(target, name, value)

    def timed_client(self, timeout, _key):
        """The plan read's own Stripe client: it gives up after ``timeout``."""

        def bounded(read):
            def call(*args, params):
                if self.answer and not self.answer.wait(timeout):
                    raise stripe.APIConnectionError('slow') from TimeoutError()
                return read(*args, **params)

            return call

        invoices = SimpleNamespace(list=bounded(self.list_bill), retrieve=bounded(self.retrieve_bill))
        return SimpleNamespace(invoices=invoices), TimeoutError

    def add(self, *bills):
        self.bills.update({b['id']: b for b in bills})
        self.sub['latest_invoice'] = bills[0]['id']

    def _maybe_fail(self, name):
        if self.fail.get(name):
            raise self.fail[name].pop(0)

    def retrieve_plan(self, _id, **_params):
        self._maybe_fail('retrieve_plan')
        return stripe.Subscription.construct_from(self.sub, 'k')

    def modify_plan(self, _id, **params):
        self.writes.append(('plan', params))
        self.sub.update({**params, 'metadata': {**self.sub['metadata'], **params.get('metadata', {})}})
        return self.retrieve_plan(_id)

    def cancel_plan(self, _id):
        self._maybe_fail('cancel_plan')
        if self.during_end:
            self.during_end()
        if self.sub['status'] == 'canceled':
            raise gone('No such subscription: sub_1')
        self.writes.append('end')
        self.sub['status'] = 'canceled'
        return self.retrieve_plan(_id)

    def list_bill(self, **_params):
        self.reads += 1
        self._maybe_fail('list_bill')
        return stripe.ListObject.construct_from({'data': list(self.bills.values())}, 'k')

    def retrieve_bill(self, invoice_id, **_params):
        return stripe.Invoice.construct_from(self.bills[invoice_id], 'k')

    def modify_bill(self, invoice_id, auto_advance, metadata=None):
        self._maybe_fail('modify_bill')
        if self.during_stop:
            self.during_stop()
        if self.bills[invoice_id]['status'] == 'paid':
            raise gone()
        self.writes.append(('collect', invoice_id, auto_advance))
        self.bills[invoice_id].update(auto_advance=auto_advance)
        self.bills[invoice_id].setdefault('metadata', {}).update(metadata or {})
        return self.retrieve_bill(invoice_id)

    def retrieve_schedule(self, _id, **_params):
        return self.schedule

    def void_invoice_bill(self, *_args, **_params):
        pytest.fail('voided an invoice')

    def pay(self, invoice_id):
        self.bills[invoice_id].update(bill(invoice_id, 'paid'))

    @property
    def ended(self):
        return self.sub['status'] == 'canceled'

    def switch(self):
        self._maybe_fail('switch')
        return self.switches

    def collecting(self):
        return [i for i, b in self.bills.items() if b['auto_advance'] and b['status'] in ('draft', 'open')]


class Users:
    """The one stored owner, with only the calls a cancel makes."""

    def __init__(self, stored):
        self.stored = stored

    def get_user_subscription(self, *_args, **_params):
        return payment.Subscription(stripe_subscription_id='sub_1')

    def get_stripe_customer_id(self, _uid):
        return 'cus_1'

    def get_user_by_stripe_customer_id(self, _customer):
        return {'uid': 'user-1'}

    def stripe_renewal_state(self, _uid):
        return {'revision': 'r'}

    def set_stripe_renewal_state(self, *_args, **_params):
        self.stored.append('active until')
        return True

    def clear_stripe_renewal_state(self, *_args, ended_at=None):
        self.stored.append(('ended', ended_at))
        return True


@pytest.fixture
def world(monkeypatch):
    fake = Stripe(monkeypatch)
    fake.switches = StrictFirestore({SWITCH: {'enabled': True, 'percent': 100}})
    monkeypatch.setattr(stripe_checkout, 'get_data_plane_firestore_client', fake.switch)
    monkeypatch.setattr(unpaid_cancellation, 'enabled', READ_SWITCH)
    fake.reports, fake.stored, fake.projected = [], [], []
    monkeypatch.setattr(unpaid_cancellation, 'record_fallback', lambda **fields: fake.reports.append(fields))
    users = Users(fake.stored)
    for module in (payment, retention_offer, unpaid_cancellation):
        monkeypatch.setattr(module, 'users_db', users)
    monkeypatch.setattr(payment.stripe_utils, 'plan_cancellation_ids', lambda *a: ({'sub_1'}, True))
    monkeypatch.setattr(payment, 'record_subscription_event', lambda **fields: None)

    async def project(event, _tasks):
        fake.projected.append(event['data']['object'].get('status'))
        return {'status': 'success'}

    monkeypatch.setattr(payment, '_handle_stripe_event', project)
    return fake


def app_cancel(_world):
    return payment.cancel_subscription_endpoint(payment.CancelSubscriptionRequest(), uid='user-1')


def deliver(world, monkeypatch, previous=None, **changes):
    event = {
        'id': 'evt_1',
        'type': 'customer.subscription.updated',
        'data': {'object': {**world.sub, **changes}, 'previous_attributes': previous or {}},
    }
    return receive(monkeypatch, event)


def receive(monkeypatch, event):
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *a: event)
    request = SimpleNamespace(body=lambda: asyncio.sleep(0, b''))
    return asyncio.run(payment.stripe_webhook(request, 'signature'))


def portal_cancel(world, monkeypatch):
    """Stripe's portal, Support and the Dashboard only set the flag. Omi hears of it from the event."""
    world.sub['cancel_at_period_end'] = True
    return deliver(world, monkeypatch, {'cancel_at_period_end': False})


def resume(world, monkeypatch):
    """The app, the portal and Support all end up here."""
    world.sub['cancel_at_period_end'] = False
    return deliver(world, monkeypatch, {'cancel_at_period_end': True})


UNPAID = {
    'first charge after a trial, still a draft': lambda: ('active', [bill('in_new')]),
    'renewal, still a draft': lambda: (
        'active',
        [bill('in_new'), bill('in_old', 'paid', start=START - DAY, end=START)],
    ),
    'declined, retry scheduled': lambda: ('past_due', [bill('in_new', 'open')]),
    'declined twice in a row': lambda: (
        'past_due',
        [bill('in_new', 'draft'), bill('in_old', 'open', start=START - DAY, end=START)],
    ),
}


@pytest.mark.parametrize('case', UNPAID)
@pytest.mark.parametrize('path', ['app', 'portal'])
def test_cancel_in_an_unpaid_period_stops_every_invoice_and_ends_the_plan(world, monkeypatch, case, path):
    world.sub['status'], bills = UNPAID[case]()
    world.add(*bills)
    if path == 'app':
        answer = app_cancel(world)
        assert answer == {
            'status': 'ok',
            'message': 'Your plan has ended. You will not be charged for the unpaid period.',
            'notice': ENDS_TODAY,
        }
        [(state, ended_at)] = world.stored
        assert state == 'ended' and just_now(ended_at)
    else:
        assert portal_cancel(world, monkeypatch)['status'] == 'success'
        assert world.projected == []  # the snapshot still says active; the deleted event stores the end
    assert world.ended and world.collecting() == []
    assert world.writes.index('end') == len(world.writes) - 1  # collection is off before the plan ends
    assert world.reports == []


def started(invoice_id='in_new'):
    """An Indian card: Stripe takes the money about 26 hours after it started the charge."""
    return bill(invoice_id, 'open', payment_intent={'id': 'pi_1', 'status': 'processing'})


def later_extra():
    line = {'type': 'invoiceitem', 'proration': True, 'period': {'start': START, 'end': END}}
    return bill('in_extra', 'open', lines={'data': [line]})


PAID = {
    'paid period, older unpaid extra': lambda: [bill('in_new', 'paid'), bill('in_old', 'open', start=1, end=START)],
    'paid period, newer unpaid extra': lambda: [later_extra(), bill('in_new', 'paid')],
    '$0 code, still a draft': lambda: [bill('in_new', amount=0), bill('in_old', 'open', start=1, end=START)],
    '$0 code, settled': lambda: [bill('in_new', 'paid', amount=0), bill('in_old', 'open', start=1, end=START)],
    'part of the period is paid': lambda: [bill('in_new', 'open', amount_paid=500)],
    'payment under way': lambda: [started()],
}


@pytest.mark.parametrize('case', PAID)
@pytest.mark.parametrize('path', ['app', 'portal'])
def test_a_paid_period_stays_usable_and_nothing_else_is_collected(world, monkeypatch, case, path):
    world.add(*PAID[case]())
    owed = [i for i, b in world.bills.items() if b['amount_remaining']]
    if path == 'app':
        assert app_cancel(world)['message'] == 'Subscription scheduled for cancellation.'
        assert world.stored == ['active until']
    else:
        portal_cancel(world, monkeypatch)
        assert world.projected == ['active']
    assert not world.ended and world.sub['cancel_at_period_end'] is True
    assert not set(owed) & set(world.collecting())


def test_a_running_trial_stays_usable(world):
    world.sub.update(status='trialing', trial_end=END)
    world.add(bill('in_trial', 'paid', amount=0), bill('in_old', 'open', start=1, end=START))
    app_cancel(world)
    assert not world.ended and world.collecting() == []


@pytest.mark.parametrize('term', ['prepaid year', 'store grant', 'prepaid code'])
def test_a_term_paid_in_the_shop_outlives_an_unpaid_invoice(world, monkeypatch, term):
    if term == 'prepaid year':
        coupon = {'id': next(iter(prepaid_year.COUPON_IDS)), 'percent_off': 100}
        world.sub['discount'] = {'coupon': coupon, 'start': START, 'end': START + 365 * DAY}
    elif term == 'store grant':
        world.sub['metadata']['shopify_order'] = '1'
        world.sub['trial_end'] = END
    else:
        world.sub['metadata']['prepaid_code_redemption'] = '1'
        world.sub['cancel_at'] = END
    world.add(bill('in_new', 'open'))
    portal_cancel(world, monkeypatch)
    assert not world.ended and world.collecting() == []


@pytest.mark.parametrize('path', ['app', 'portal'])
def test_a_charge_in_the_same_moment_keeps_the_period_it_paid(world, monkeypatch, path):
    world.add(bill('in_new', 'open'))
    world.during_stop = lambda: world.pay('in_new')
    if path == 'app':
        assert app_cancel(world)['message'] == 'Subscription scheduled for cancellation.'
        assert world.stored == ['active until']
    else:
        portal_cancel(world, monkeypatch)
        assert world.projected == ['active']
    assert not world.ended and world.reports == []


def test_a_refused_stop_of_an_invoice_still_owed_is_an_error(world):
    world.add(bill('in_new', 'open'))
    world.fail['modify_bill'] = [gone()]
    with pytest.raises(HTTPException) as refused:
        app_cancel(world)
    assert refused.value.status_code == 503 and not world.ended


@pytest.mark.parametrize('step', ['list_bill', 'modify_bill', 'cancel_plan'])
def test_a_failed_stripe_call_is_reported_and_the_next_tap_finishes(world, step):
    world.add(bill('in_new'))
    world.fail[step] = [stripe.APIConnectionError('down')]
    with pytest.raises(HTTPException) as failed:
        app_cancel(world)
    assert failed.value.status_code == 503
    assert [r['to_mode'] for r in world.reports] == ['webhook_retry'] and world.stored == []
    app_cancel(world)
    assert world.ended and world.collecting() == []


@pytest.mark.parametrize('step', ['list_bill', 'modify_bill', 'cancel_plan'])
def test_a_failed_event_still_stores_the_cancel_and_is_delivered_again(world, monkeypatch, step):
    world.add(bill('in_new'))
    world.fail[step] = [stripe.APIConnectionError('down')]
    with pytest.raises(HTTPException) as failed:
        portal_cancel(world, monkeypatch)
    assert failed.value.status_code == 503 and world.projected == ['active']
    assert [r['to_mode'] for r in world.reports] == ['stripe_redelivery']
    deliver(world, monkeypatch)
    assert world.ended and world.collecting() == []


def test_the_app_and_its_own_event_can_finish_together(world):
    world.add(bill('in_new'))
    world.during_end = lambda: world.sub.update(status='canceled')
    assert app_cancel(world)['message'].startswith('Your plan has ended.')


def test_an_owner_who_resumed_is_charged_as_usual(world, monkeypatch):
    """A late cancel event finds a plan that renews again: its next invoice stays collected."""
    world.add(bill('in_new'))
    deliver(world, monkeypatch, cancel_at_period_end=True)
    assert not world.ended and world.collecting() == ['in_new'] and world.projected == ['active']


def test_a_resumed_plan_is_charged_for_what_the_cancel_had_stopped(world, monkeypatch):
    """The end call failed, so the owner still had a plan to resume. It must not run on without a charge."""
    world.add(bill('in_new'), bill('in_paused', 'open', auto_advance=False))
    world.fail['cancel_plan'] = [stripe.APIConnectionError('down')]
    with pytest.raises(HTTPException):
        app_cancel(world)
    assert not world.ended and world.collecting() == []
    world.fail['modify_bill'] = [stripe.APIConnectionError('down')]
    with pytest.raises(HTTPException) as failed:
        resume(world, monkeypatch)
    assert failed.value.status_code == 503 and world.projected == ['active']
    resume(world, monkeypatch)
    assert world.collecting() == ['in_new']  # and not the one something else had paused
    resume(world, monkeypatch)
    assert [w for w in world.writes if w[0] == 'collect'] == [('collect', 'in_new', False), ('collect', 'in_new', True)]


@pytest.mark.parametrize('path', ['app', 'portal'])
def test_an_owner_who_resumes_while_the_cancel_runs_keeps_the_plan_and_its_charge(world, monkeypatch, path):
    world.add(bill('in_new'))
    world.during_stop = lambda: world.sub.update(cancel_at_period_end=False)
    app_cancel(world) if path == 'app' else portal_cancel(world, monkeypatch)
    assert not world.ended and world.collecting() == ['in_new']


def test_a_cancel_during_a_resume_wins(world, monkeypatch):
    world.add(bill('in_new', auto_advance=False, metadata={'stopped_by_cancel': 'true'}))
    world.during_stop = lambda: world.sub.update(cancel_at_period_end=True)
    resume(world, monkeypatch)
    assert world.ended and world.collecting() == []


def test_a_late_cancel_event_repairs_a_resumed_plan(world, monkeypatch):
    world.add(bill('in_new', auto_advance=False, metadata={'stopped_by_cancel': 'true'}))
    deliver(world, monkeypatch, cancel_at_period_end=True)
    assert not world.ended and world.collecting() == ['in_new']


def test_a_resumed_app_subscription_is_charged_again(world, monkeypatch):
    world.add(bill('in_new', 'open'))
    marketplace_cancel(world, monkeypatch)
    assert world.collecting() == []
    resume(world, monkeypatch)
    assert world.collecting() == ['in_new']


def test_an_unpaid_invoice_is_never_voided_so_its_owner_can_still_pay(world):
    world.sub['status'] = 'past_due'
    world.add(bill('in_new', 'open'))
    app_cancel(world)
    assert world.bills['in_new']['status'] == 'open'


FAILED_PAYMENT = {'id': 'in_new', 'subscription': 'sub_1', 'customer': 'cus_1'}
FIXED_TERMS = {
    'more periods to come': {'cancel_at': END + 300 * DAY, 'canceled_at': START + 60},
    'in its last period': {'cancel_at': END - 3600, 'canceled_at': START - 90 * DAY},
    'sold for one period': {'cancel_at': END, 'canceled_at': START},
}


@pytest.mark.parametrize('term', FIXED_TERMS)
def test_a_fixed_term_is_owed_to_its_end(world, monkeypatch, term):
    world.add(bill('in_new', 'open'))
    world.sub.update(FIXED_TERMS[term])
    deliver(world, monkeypatch, {'cancel_at': None})
    assert world.writes == [] and world.projected == ['active']


def test_an_end_date_the_owner_set_in_this_period_is_a_cancel(world, monkeypatch):
    world.add(bill('in_new', 'open'))
    world.sub.update(cancel_at=END, canceled_at=START + 60)
    deliver(world, monkeypatch)
    assert world.ended


def test_a_fixed_term_ends_when_its_owner_cancels(world, monkeypatch):
    world.add(bill('in_new', 'open'))
    world.sub.update(FIXED_TERMS['in its last period'])
    app_cancel(world)
    assert world.ended


@pytest.mark.parametrize('cancelled', [True, False])
def test_a_cancel_before_a_prepaid_year_stops_the_month_and_keeps_the_year(world, cancelled):
    """Stripe sets ``cancel_at`` only in the last phase. Until then the plan looks as if it renews."""
    year = {'start_date': END, 'end_date': END + 365 * DAY, 'coupon': next(iter(prepaid_year.COUPON_IDS)), 'items': []}
    month = {'start_date': START, 'end_date': END, 'items': []}
    world.schedule = {'phases': [month, year], 'end_behavior': 'cancel' if cancelled else 'release'}
    world.sub['schedule'] = 'sub_sched_1'
    world.add(bill('in_new'))
    unpaid_cancellation.after_cancel('user-1', world.retrieve_plan('sub_1'))
    assert not world.ended and world.collecting() == ([] if cancelled else ['in_new'])


def test_an_emailed_invoice_is_still_owed(world, monkeypatch):
    world.add(bill('in_new', 'open'))
    world.sub['collection_method'] = 'send_invoice'
    portal_cancel(world, monkeypatch)
    assert world.writes == [] and world.projected == ['active']


@pytest.mark.parametrize('stopped', [True, False])
def test_a_second_failed_payment_ends_a_cancelled_plan(world, monkeypatch, stopped):
    """The plan was past due before and stays so: Stripe reports only the failed payment."""
    world.sub.update(status='past_due', cancel_at_period_end=stopped)
    world.add(bill('in_new', 'open'))
    receive(monkeypatch, {'id': 'evt_2', 'type': 'invoice.payment_failed', 'data': {'object': dict(FAILED_PAYMENT)}})
    assert world.ended is stopped and world.collecting() == ([] if stopped else ['in_new'])


def test_the_next_tap_after_a_lost_answer_says_that_the_plan_has_ended(world):
    """Stripe ended the plan, but its answer never arrived."""
    world.add(bill('in_new', 'open'))

    def lost():
        world.sub['status'] = 'canceled'
        raise stripe.APIConnectionError('timed out')

    world.during_end = lost
    with pytest.raises(HTTPException):
        app_cancel(world)
    answer = app_cancel(world)
    assert (answer['message'][:19], answer['notice']) == ('Your plan has ended', ENDS_TODAY)
    assert [state for state, _ended_at in world.stored] == ['ended']


@pytest.mark.parametrize('status', ['open', 'paid'])
def test_a_plan_that_ended_otherwise_is_already_canceled(world, status):
    world.add(bill('in_new', status, end=START + 1) if status == 'open' else bill('in_new', status))
    world.sub.update(status='canceled', current_period_end=START + 1 if status == 'open' else END)
    answer = app_cancel(world)
    assert (answer['message'], answer['notice']) == ('Subscription already canceled.', None)


def test_an_event_for_a_plan_that_already_ended_is_left_to_its_deleted_event(world, monkeypatch):
    world.sub['status'] = 'canceled'
    deliver(world, monkeypatch, status='active', cancel_at_period_end=True)
    deliver(world, monkeypatch, {'cancel_at_period_end': True}, status='active')
    assert world.projected == [] and world.writes == []


def test_owner_without_metadata_is_found_by_customer(world, monkeypatch):
    world.sub['metadata'] = {}
    world.switches.rows[SWITCH] = {
        'enabled': True,
        'percent': 0,
        'qa_uid_sha256s': [stripe_checkout.uid_digest('user-1')],
    }
    world.add(bill('in_new'))
    portal_cancel(world, monkeypatch)
    assert world.ended


def cancel_screen(monkeypatch, locale=None):
    monkeypatch.setattr(retention_offer.retention_offer, 'get_offer', lambda _id: RetentionOffer(False, 'status'))
    return retention_offer.get_retention_offer_endpoint(uid='user-1', locale=locale).cancel_notice


def released_app_date(world):
    return asyncio.run(unpaid_cancellation.shown_period_end('user-1', world.retrieve_plan('sub_1'), END))


@pytest.mark.parametrize('case', [*UNPAID, *PAID])
def test_before_the_cancel_every_app_says_when_the_plan_would_end(world, monkeypatch, case):
    if case in UNPAID:
        world.sub['status'], bills = UNPAID[case]()
    else:
        bills = PAID[case]()
    world.add(*bills)
    said, shown = cancel_screen(monkeypatch), released_app_date(world)
    if case in UNPAID:
        assert said == ENDS_TODAY and just_now(shown)
    else:
        assert shown == END and (said is None) is (case != 'payment under way')
    assert world.writes == []


def test_a_started_payment_is_never_called_off_before_or_after_the_cancel(world, monkeypatch):
    world.add(started())
    before, answer = cancel_screen(monkeypatch), app_cancel(world)
    until = datetime.fromtimestamp(END, timezone.utc)
    assert (
        before
        == answer['notice']
        == (
            'A payment for this period has already started and may still go through. If it does, your plan stays active '
            f"until {until:%b} {until.day}, {until.year}. If it doesn't, your plan ends."
        )
    )
    assert answer['message'] == 'Subscription scheduled for cancellation.' and not world.ended
    # The payment fails: Stripe updates the plan, and that event ends it.
    world.bills['in_new']['payment_intent']['status'] = 'requires_payment_method'
    world.sub['status'] = 'past_due'
    deliver(world, monkeypatch)
    assert world.ended and world.collecting() == []


def test_stripe_refusing_to_stop_a_started_payment_does_not_fail_the_cancel(world):
    world.add(started())
    world.fail['modify_bill'] = [gone()]
    assert app_cancel(world)['status'] == 'ok' and not world.ended and world.reports == []


def test_the_notice_speaks_the_readers_language(world, monkeypatch):
    world.add(bill('in_new'))
    assert cancel_screen(monkeypatch, 'de-AT').startswith('Dieser Zeitraum ist nicht bezahlt.')
    for locale in storefront_copy.load_copy()['locales']:
        for owed in ('unpaid', 'charge_started'):
            words = unpaid_cancellation._words(owed, END, locale)
            assert '{' not in words and '..' not in words, (locale, words)


def test_unreadable_stripe_keeps_the_usual_wording(world, monkeypatch):
    world.add(bill('in_new'))
    world.fail['list_bill'] = [stripe.APIConnectionError('down') for _ in range(2)]
    assert cancel_screen(monkeypatch) is None and released_app_date(world) == END
    assert [r['to_mode'] for r in world.reports] == ['renewal_date_shown'] * 2
    assert unpaid_cancellation.notice('user-1', None, None) is None


def plan_read(world, seconds):
    """The date inside the plan read, whose budget a slow answer would use up: a 503."""
    request = SimpleNamespace(scope={}, state=SimpleNamespace(), headers={})
    budget = ListReadBudget.for_request(request, route='plan', seconds=seconds, strict_documents=True)
    date = unpaid_cancellation.shown_period_end('user-1', world.sub, END)
    return asyncio.run(billing_reads.run_billing_read(budget, lambda: date))


@pytest.mark.parametrize('seconds', [20, 1.5, 0.5])
def test_a_slow_stripe_does_not_fail_or_hold_up_the_plan_read(world, monkeypatch, seconds):
    monkeypatch.setattr(unpaid_cancellation, 'OPTIONAL_READ_SECONDS', 0.6)
    world.add(bill('in_new'))
    world.answer = threading.Event()  # never comes, so asyncio.run returns only if the thread gives up too
    assert plan_read(world, seconds) == END
    assert [r['to_mode'] for r in world.reports] == ['renewal_date_shown']


@pytest.mark.parametrize('rows', [{}, None])
def test_a_slow_switch_does_not_fail_the_plan_read(world, rows):
    def get(_document, *, timeout=None, retry=None):
        raise DeadlineExceeded('slow')

    slow = SimpleNamespace(get=lambda **params: budget_firestore_rpc(get)(None, **params))
    world.switches = StrictFirestore(rows)
    if rows is None:
        world.switches = SimpleNamespace(collection=lambda _: SimpleNamespace(document=lambda _: slow))
    world.add(bill('in_new'))
    assert plan_read(world, 20) == END


@pytest.mark.parametrize('settled', ['paid long ago', 'already cancelled', 'in its trial'])
def test_the_plan_read_asks_stripe_only_around_an_unpaid_renewal(world, settled):
    world.sub.update(
        {
            'paid long ago': {'current_period_start': START - DAY},
            'already cancelled': {'cancel_at_period_end': True},
            'in its trial': {'status': 'trialing'},
        }[settled]
    )
    assert released_app_date(world) == END and world.reads == 0


def marketplace_cancel(world, monkeypatch):
    world.sub['metadata']['app_id'] = 'app-1'
    monkeypatch.setattr(payment, 'find_app_subscription', lambda *a, **k: {'id': 'sub_1'})
    monkeypatch.setattr(payment.apps_db, 'get_paid_app_subscription_ids', lambda *a: ['sub_1'])
    monkeypatch.setattr(payment.stripe_utils, 'find_app_subscription_ids', lambda *a: [])
    return payment.cancel_app_subscription('app-1', uid='user-1')


@pytest.mark.parametrize('status', ['draft', 'open', 'paid'])
def test_a_marketplace_app_is_not_charged_and_keeps_the_access_its_dialog_promises(world, monkeypatch, status):
    world.add(bill('in_new', status))
    answer = marketplace_cancel(world, monkeypatch)
    portal_cancel(world, monkeypatch)
    assert (answer['cancel_at_period_end'], answer['current_period_end']) == (True, END)
    assert not world.ended and world.collecting() == []


@pytest.mark.parametrize('state', ['cancelled', 'ended', 'renewing'])
def test_a_declined_monthly_switch_never_puts_collection_back_on_a_cancelled_plan(world, state):
    world.sub.update(status='past_due', cancel_at_period_end=state == 'cancelled')
    if state == 'ended':
        world.sub['status'] = 'canceled'
    world.add(bill('in_new', 'open', auto_advance=False))
    assert monthly_switch.restore_collection('user-1', 'sub_1', 'in_new') is True
    assert world.collecting() == (['in_new'] if state == 'renewing' else [])
    assert (('collect', 'in_new', True) in world.writes) is (state == 'renewing')  # not even for a moment


def test_a_cancel_right_after_a_declined_monthly_switch_stops_the_charge_again(world):
    world.sub['status'] = 'past_due'
    world.add(bill('in_new', 'open', auto_advance=False))
    world.during_stop = lambda: world.sub.update(cancel_at_period_end=True)
    assert monthly_switch.restore_collection('user-1', 'sub_1', 'in_new') is True
    assert world.ended and world.collecting() == []


@pytest.mark.parametrize(
    'rule', [None, {'enabled': True, 'percent': 0}, {'enabled': True, 'percent': 100, 'disabled': True}]
)
def test_switch_off_changes_nothing(world, monkeypatch, rule):
    world.switches.rows.pop(SWITCH)
    if rule:
        world.switches.rows[SWITCH] = rule
    world.add(bill('in_new'))
    assert cancel_screen(monkeypatch) is None and released_app_date(world) == END
    assert set(RESPONSE_NOW) == set(retention_offer._response(RetentionOffer(False, 'status')).model_dump())
    assert app_cancel(world) == {
        'status': 'ok',
        'message': 'Subscription scheduled for cancellation.',
        'notice': None,
    }
    world.fail['retrieve_plan'] = [stripe.APIConnectionError('down') for _ in range(3)]  # and Stripe is not asked
    deliver(world, monkeypatch)
    resume(world, monkeypatch)
    receive(monkeypatch, {'id': 'evt_2', 'type': 'invoice.payment_failed', 'data': {'object': dict(FAILED_PAYMENT)}})
    assert not world.ended and world.collecting() == ['in_new'] and world.projected == ['active', 'active', None]
    assert world.reads == 0 and len(world.fail['retrieve_plan']) == 3


def test_one_slow_read_of_the_switch_is_read_again(world, monkeypatch):
    world.add(bill('in_new'))
    world.fail['switch'] = [ServiceUnavailable('slow')]
    portal_cancel(world, monkeypatch)
    assert world.ended and world.reports == []


def test_an_unreadable_switch_leaves_the_cancel_to_the_event(world, monkeypatch):
    world.switches = None
    world.add(bill('in_new'))
    assert app_cancel(world)['status'] == 'ok'
    with pytest.raises(HTTPException) as failed:
        deliver(world, monkeypatch)
    assert failed.value.status_code == 503
    assert [r['to_mode'] for r in world.reports] == ['webhook_retry', 'renewal_date_shown', 'stripe_redelivery']
