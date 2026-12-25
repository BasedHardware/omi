"""A cancelled plan is never charged for a period its owner refused, and never loses a period that is paid.

The cancel routes and the webhook run for real against a small Stripe stand-in.
"""

import asyncio
import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from config import prepaid_year  # noqa: E402
from database import stripe_checkout  # noqa: E402
from routers import payment, retention_offer, users as users_route  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore  # noqa: E402
from utils import monthly_switch, storefront_copy, unpaid_cancellation  # noqa: E402
from utils.retention_offer import RetentionOffer  # noqa: E402

DAY = 86400
START = int(time.time()) - 600
END = START + 30 * DAY
SWITCH = ('ops_kill_switches', 'unpaid_cancellation')
READ_SWITCH = unpaid_cancellation.enabled
ENDS_TODAY = (
    "This period isn't paid, so your plan ends today and you won't be charged for it. You'll be moved to the Free plan."
)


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
        for name in ('retrieve', 'modify', 'cancel'):
            monkeypatch.setattr(stripe.Subscription, name, getattr(self, f'{name}_plan'))
        for name in ('list', 'modify', 'retrieve'):
            monkeypatch.setattr(stripe.Invoice, name, getattr(self, f'{name}_bill'))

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
        self.sub.update(params)
        return self.retrieve_plan(_id)

    def cancel_plan(self, _id):
        self._maybe_fail('cancel_plan')
        if self.sub['status'] == 'canceled':
            raise gone('No such subscription: sub_1')
        self.writes.append('end')
        self.sub['status'] = 'canceled'
        return self.retrieve_plan(_id)

    def list_bill(self, **_params):
        self._maybe_fail('list_bill')
        return stripe.ListObject.construct_from({'data': list(self.bills.values())}, 'k')

    def retrieve_bill(self, invoice_id, **_params):
        return stripe.Invoice.construct_from(self.bills[invoice_id], 'k')

    def modify_bill(self, invoice_id, auto_advance):
        self._maybe_fail('modify_bill')
        if self.during_stop:
            self.during_stop()
        if self.bills[invoice_id]['status'] == 'paid':
            raise gone()
        self.writes.append(('collect', invoice_id, auto_advance))
        self.bills[invoice_id]['auto_advance'] = auto_advance
        return self.retrieve_bill(invoice_id)

    def pay(self, invoice_id):
        self.bills[invoice_id].update(bill(invoice_id, 'paid'))

    @property
    def ended(self):
        return self.sub['status'] == 'canceled'

    def collecting(self):
        return [i for i, b in self.bills.items() if b['auto_advance'] and b['status'] in ('draft', 'open')]


@pytest.fixture
def world(monkeypatch):
    fake = Stripe(monkeypatch)
    fake.switches = StrictFirestore({SWITCH: {'enabled': True, 'percent': 100}})
    monkeypatch.setattr(stripe_checkout, 'get_data_plane_firestore_client', lambda: fake.switches)
    monkeypatch.setattr(unpaid_cancellation, 'enabled', READ_SWITCH)
    fake.reports, fake.stored, fake.projected = [], [], []
    monkeypatch.setattr(unpaid_cancellation, 'record_fallback', lambda **fields: fake.reports.append(fields))
    users = payment.users_db
    monkeypatch.setattr(
        users, 'get_user_subscription', lambda *a, **k: payment.Subscription(stripe_subscription_id='sub_1')
    )
    monkeypatch.setattr(users, 'get_stripe_customer_id', lambda uid: 'cus_1')
    monkeypatch.setattr(users, 'stripe_renewal_state', lambda uid: {'revision': 'r'})
    monkeypatch.setattr(users, 'set_stripe_renewal_state', lambda *a, **k: fake.stored.append('active until') or True)
    monkeypatch.setattr(
        users, 'clear_stripe_renewal_state', lambda *a, ended_at=None: fake.stored.append(('ended', ended_at)) or True
    )
    monkeypatch.setattr(payment.stripe_utils, 'plan_cancellation_ids', lambda *a: ({'sub_1'}, True))
    monkeypatch.setattr(payment, 'record_subscription_event', lambda **fields: None)

    async def project(event, _tasks):
        fake.projected.append(event['data']['object']['status'])
        return {'status': 'success'}

    monkeypatch.setattr(payment, '_handle_stripe_event', project)
    return fake


def app_cancel(_world):
    return payment.cancel_subscription_endpoint(payment.CancelSubscriptionRequest(), uid='user-1')


def deliver(world, monkeypatch, **changes):
    event = {
        'id': 'evt_1',
        'type': 'customer.subscription.updated',
        'data': {'object': {**world.sub, **changes}, 'previous_attributes': {'cancel_at_period_end': False}},
    }
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *a: event)
    request = SimpleNamespace(body=lambda: asyncio.sleep(0, b''))
    return asyncio.run(payment.stripe_webhook(request, 'signature'))


def portal_cancel(world, monkeypatch):
    """Stripe's portal, Support and the Dashboard only set the flag. Omi hears of it from the event."""
    world.sub['cancel_at_period_end'] = True
    return deliver(world, monkeypatch)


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
        assert state == 'ended' and abs(ended_at - time.time()) < 5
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


def test_the_app_and_its_own_event_can_finish_together(world, monkeypatch):
    world.add(bill('in_new'))
    real = world.cancel_plan

    def ended_by_the_other(plan_id):
        real(plan_id)
        return real(plan_id)

    monkeypatch.setattr(stripe.Subscription, "cancel", ended_by_the_other)
    assert app_cancel(world)['message'].startswith('Your plan has ended.')


def test_an_owner_who_resumed_is_charged_as_usual(world, monkeypatch):
    """A late cancel event finds a plan that renews again: its next invoice stays collected."""
    world.add(bill('in_new'))
    deliver(world, monkeypatch, cancel_at_period_end=True)
    assert not world.ended and world.collecting() == ['in_new'] and world.projected == ['active']


def test_an_unpaid_invoice_is_never_voided_so_its_owner_can_still_pay(world, monkeypatch):
    monkeypatch.setattr(stripe.Invoice, 'void_invoice', lambda *a, **k: pytest.fail('voided'))
    world.sub['status'] = 'past_due'
    world.add(bill('in_new', 'open'))
    app_cancel(world)
    assert world.bills['in_new']['status'] == 'open'


def test_a_fixed_term_and_an_emailed_invoice_are_still_owed(world, monkeypatch):
    world.add(bill('in_new', 'open'))
    world.sub['cancel_at'] = END + 300 * DAY
    deliver(world, monkeypatch)
    world.sub.update(cancel_at=None, collection_method='send_invoice')
    portal_cancel(world, monkeypatch)
    assert world.writes == [] and world.projected == ['active', 'active']


def test_an_event_for_a_plan_that_already_ended_is_left_to_its_deleted_event(world, monkeypatch):
    world.sub['status'] = 'canceled'
    deliver(world, monkeypatch, status='active', cancel_at_period_end=True)
    assert world.projected == [] and world.writes == []


def test_owner_without_metadata_is_found_by_customer(world, monkeypatch):
    world.sub['metadata'] = {}
    world.switches.rows[SWITCH] = {
        'enabled': True,
        'percent': 0,
        'qa_uid_sha256s': [stripe_checkout.uid_digest('user-1')],
    }
    monkeypatch.setattr(payment.users_db, 'get_user_by_stripe_customer_id', lambda customer: {'uid': 'user-1'})
    world.add(bill('in_new'))
    portal_cancel(world, monkeypatch)
    assert world.ended


def cancel_screen(monkeypatch, locale=None):
    monkeypatch.setattr(retention_offer.retention_offer, 'get_offer', lambda _id: RetentionOffer(False, 'status'))
    return retention_offer.get_retention_offer_endpoint(uid='user-1', locale=locale).cancel_notice


def released_app_date(world):
    return unpaid_cancellation.shown_period_end('user-1', world.retrieve_plan('sub_1'), END)


@pytest.mark.parametrize('case', [*UNPAID, *PAID])
def test_before_the_cancel_every_app_says_when_the_plan_would_end(world, monkeypatch, case):
    if case in UNPAID:
        world.sub['status'], bills = UNPAID[case]()
    else:
        bills = PAID[case]()
    world.add(*bills)
    said, shown = cancel_screen(monkeypatch), released_app_date(world)
    if case in UNPAID:
        assert said == ENDS_TODAY and abs(shown - time.time()) < 5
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


@pytest.mark.parametrize('settled', ['paid long ago', 'already cancelled', 'in its trial'])
def test_the_plan_read_asks_stripe_only_around_an_unpaid_renewal(world, monkeypatch, settled):
    monkeypatch.setattr(stripe.Invoice, 'list', lambda **k: pytest.fail('read invoices'))
    world.sub.update(
        {
            'paid long ago': {'current_period_start': START - DAY},
            'already cancelled': {'cancel_at_period_end': True},
            'in its trial': {'status': 'trialing'},
        }[settled]
    )
    assert released_app_date(world) == END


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


@pytest.mark.parametrize(
    'rule', [None, {'enabled': True, 'percent': 0}, {'enabled': True, 'percent': 100, 'disabled': True}]
)
def test_switch_off_changes_nothing(world, monkeypatch, rule):
    world.switches.rows.pop(SWITCH)
    if rule:
        world.switches.rows[SWITCH] = rule
    world.add(bill('in_new'))
    monkeypatch.setattr(stripe.Invoice, 'list', lambda **k: pytest.fail('read invoices'))
    assert cancel_screen(monkeypatch) is None and released_app_date(world) == END
    assert app_cancel(world) == {
        'status': 'ok',
        'message': 'Subscription scheduled for cancellation.',
        'notice': None,
    }
    deliver(world, monkeypatch)
    assert not world.ended and world.collecting() == ['in_new'] and world.projected == ['active']


def test_an_unreadable_switch_leaves_the_cancel_to_the_event(world, monkeypatch):
    def down():
        raise RuntimeError('firestore down')

    monkeypatch.setattr(stripe_checkout, 'get_data_plane_firestore_client', down)
    world.add(bill('in_new'))
    assert app_cancel(world)['status'] == 'ok'
    with pytest.raises(HTTPException) as failed:
        deliver(world, monkeypatch)
    assert failed.value.status_code == 503
    assert [r['to_mode'] for r in world.reports] == ['webhook_retry', 'renewal_date_shown', 'stripe_redelivery']


def plan_read(world, monkeypatch, platform):
    """GET /v1/users/me/subscription as a released app reads it, around its own Stripe snapshot."""
    stored = payment.Subscription(plan='plus', stripe_subscription_id='sub_1', current_period_end=END)

    def refresh(_uid, subscription, *, force_refresh, stripe_snapshot):
        if stripe_snapshot is not None:
            stripe_snapshot.update(world.sub)
        return subscription

    monkeypatch.setattr(users_route.users_db, 'is_byok_active', lambda _uid: False)
    monkeypatch.setattr(users_route, 'is_marketplace_reviewer', lambda _uid: False)
    for name in ('get_user_subscription', 'get_user_valid_subscription'):
        monkeypatch.setattr(users_route, name, lambda _uid: stored.model_copy())
    monkeypatch.setattr(users_route, 'reconcile_basic_plan_with_stripe', AsyncMock())
    monkeypatch.setattr(users_route.screen_vector_entitlements, 'needs_billed_identity', lambda *a, **k: True)
    monkeypatch.setattr(users_route.screen_vector_entitlements, 'refresh_subscription', refresh)
    monkeypatch.setattr(users_route, 'free_plan_has_monthly_minutes', lambda *a: False)
    monkeypatch.setattr(users_route, '_read_subscription_usage', lambda *a: {})
    monkeypatch.setattr(users_route, 'get_paid_plan_definitions', lambda: [])
    monkeypatch.setattr(users_route, 'should_hide_subscription_ui', lambda *a: False)
    monkeypatch.setattr(users_route.auto_monthly, 'monthly_move', lambda _uid: None)
    quota = {'has_access': True, 'is_paid': True}
    monkeypatch.setattr(
        users_route, 'get_phone_call_quota_snapshot', lambda _uid: SimpleNamespace(to_client_dict=lambda: quota)
    )
    chat = {'limit': None, 'used': 0, 'allowed': True, 'unit': 'questions', 'reset_at': None}
    monkeypatch.setattr(users_route, 'get_chat_quota_snapshot', lambda *a, **k: chat)
    read = users_route._user_subscription_response('user-1', platform, '1.0.528', {}, None)
    return asyncio.run(read).subscription


@pytest.mark.parametrize('platform', ['ios', 'android', 'macos'])
@pytest.mark.parametrize('status', ['draft', 'paid'])
def test_a_released_app_reads_today_for_a_period_a_cancel_would_end_today(world, monkeypatch, platform, status):
    world.add(bill('in_new', status))
    shown = plan_read(world, monkeypatch, platform)
    # The desktop apps cancel in Stripe's portal and show no date of their own.
    if status == 'draft' and platform != 'macos':
        assert abs(shown.current_period_end - time.time()) < 5
    else:
        assert shown.current_period_end == END
    assert shown.plan != 'basic' and shown.cancel_at_period_end is False


@pytest.mark.parametrize('ended_at, stored_end', [(None, None), (START + 60, START + 60), (END + 60, None)])
def test_a_plan_that_ended_early_is_stored_as_over(monkeypatch, ended_at, stored_end):
    users_db = payment.users_db
    row = {'subscription': {'plan': 'plus', 'stripe_subscription_id': 'sub_1', 'current_period_end': END}}
    written = {}
    document = SimpleNamespace(get=lambda **_: SimpleNamespace(to_dict=lambda: row))
    transaction = SimpleNamespace(update=lambda _document, updates: written.update(updates))
    monkeypatch.setattr(
        users_db, 'db', SimpleNamespace(collection=lambda _: SimpleNamespace(document=lambda _: document))
    )
    monkeypatch.setattr(users_db, 'run_transactional', lambda _db, clear, **_: clear.to_wrap(transaction))
    monkeypatch.setattr(users_db, 'invalidate_subscription', lambda _uid: None)
    assert users_db.clear_stripe_renewal_state.__wrapped__('user-1', 'sub_1', ended_at=ended_at) is True
    assert written.get('subscription.current_period_end') == stored_end
    assert written['subscription.cancel_at_period_end'] is True
