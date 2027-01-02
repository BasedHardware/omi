"""Superwall custom store events for Superwall-sold Stripe subscriptions.

The mapping follows https://superwall.com/docs/integrations/custom-stores/events. Fixtures are
shaped like the 2024-04-10 payloads the live webhook receives.
"""

import asyncio
import copy

import httpx
import pytest

from utils import superwall_revenue as sw

UID = 'user-fixture'
SUB = 'sub_fixture'
MONTHLY = 'price_fixture_pro_monthly'
YEARLY = 'price_fixture_pro_yearly'
OTHER = 'price_fixture_other_plan'
CTID = '9F2C1D3E-4B5A-4C6D-8E7F-0A1B2C3D4E5F'
TRIAL_START = 1765238400  # 2025-12-09T00:00:00Z
TRIAL_END = TRIAL_START + 7 * 86400
PAID_END = TRIAL_END + 31 * 86400


@pytest.fixture(autouse=True)
def pro_prices(monkeypatch):
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', MONTHLY)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', YEARLY)
    monkeypatch.setenv('STRIPE_PLUS_MONTHLY_PRICE_ID', OTHER)


def _price(price_id=MONTHLY, interval='month'):
    return {'id': price_id, 'recurring': {'interval': interval, 'interval_count': 1}}


def _metadata(marked=True, uid=UID, ctid=None):
    metadata = {'sub_type': 'unlimited'}
    if uid is not None:
        metadata['uid'] = uid
    if marked:
        metadata['superwall'] = '1'
    if ctid:
        metadata['superwall_custom_transaction_id'] = ctid
    return metadata


def _subscription(status='trialing', start=TRIAL_START, end=TRIAL_END, trial=True, price=None, **changes):
    return {
        'id': SUB,
        'object': 'subscription',
        'status': status,
        'metadata': _metadata(),
        'current_period_start': start,
        'current_period_end': end,
        'trial_start': TRIAL_START if trial else None,
        'trial_end': TRIAL_END if trial else None,
        'cancel_at_period_end': False,
        'cancel_at': None,
        'latest_invoice': 'in_fixture_1',
        'cancellation_details': {'reason': None},
        'items': {'data': [{'price': price or _price()}]},
    } | changes


def _invoice(
    reason='subscription_create',
    total=0,
    start=TRIAL_START,
    end=TRIAL_END,
    currency='usd',
    price=None,
    invoice_id='in_fixture_1',
    metadata=None,
    **changes,
):
    return {
        'id': invoice_id,
        'object': 'invoice',
        'billing_reason': reason,
        'currency': currency,
        'subscription': SUB,
        'subscription_details': {'metadata': _metadata() if metadata is None else metadata},
        'subtotal': total,
        'total': total,
        'total_excluding_tax': total,
        'lines': {
            'has_more': False,
            'data': [{'amount': total, 'period': {'start': start, 'end': end}, 'price': price or _price()}],
        },
    } | changes


def _event(kind, obj, previous=None, event_id='evt_fixture', created=TRIAL_START + 5, livemode=False):
    data = {'object': obj}
    if previous is not None:
        data['previous_attributes'] = previous
    return {'id': event_id, 'type': kind, 'created': created, 'livemode': livemode, 'data': data}


def _one(built):
    assert built.skipped is None, built.skipped
    assert len(built.events) == 1
    return built.events[0]


# --- mapping --------------------------------------------------------------------------------


def test_trial_start_is_a_free_initial_purchase():
    invoice = _invoice(metadata=_metadata(ctid=CTID))
    event = _one(sw.build_events(_event('invoice.paid', invoice), subscription=_subscription()))
    assert event == {
        'event_id': 'evt_fixture:initial_purchase',
        'type': 'initial_purchase',
        'app_user_id': UID,
        'product_id': 'omi_pro_monthly',
        'subscription_id': SUB,
        'transaction_id': 'in_fixture_1',
        'custom_transaction_id': CTID,
        'environment': 'sandbox',
        'occurred_at': '2025-12-09T00:00:05Z',
        'purchased_at': '2025-12-09T00:00:00Z',
        'expires_at': '2025-12-16T00:00:00Z',
        'period_type': 'trial',
        'price': {'amount': '0', 'currency': 'USD'},
    }


def test_paid_start_reports_what_was_paid_after_discounts_and_before_tax():
    # $269.91 yearly, 20 % off, plus tax that is not revenue.
    invoice = _invoice(
        total=23322,
        total_excluding_tax=21593,
        subtotal=26991,
        start=TRIAL_START,
        end=TRIAL_START + 365 * 86400,
        price=_price(YEARLY, 'year'),
    )
    subscription = _subscription('active', TRIAL_START, TRIAL_START + 365 * 86400, trial=False)
    event = _one(sw.build_events(_event('invoice.paid', invoice, livemode=True), subscription=subscription))
    assert event['type'] == 'initial_purchase'
    assert event['period_type'] == 'normal'
    assert event['product_id'] == 'omi_pro_yearly'
    assert event['price'] == {'amount': '215.93', 'currency': 'USD'}
    assert event['environment'] == 'production'
    assert 'custom_transaction_id' not in event


def test_tax_is_subtracted_when_the_payload_has_no_pretax_total():
    invoice = _invoice(total=3299, total_excluding_tax=None, tax=300, start=TRIAL_START, end=PAID_END)
    subscription = _subscription('active', TRIAL_START, PAID_END, trial=False)
    assert _one(sw.build_events(_event('invoice.paid', invoice), subscription=subscription))['price']['amount'] == (
        '29.99'
    )


def test_first_paid_period_after_a_trial_is_a_trial_conversion():
    invoice = _invoice('subscription_cycle', 2999, TRIAL_END, PAID_END, invoice_id='in_fixture_2')
    subscription = _subscription('active', TRIAL_END, PAID_END)
    event = _one(sw.build_events(_event('invoice.paid', invoice), subscription=subscription))
    assert event['type'] == 'renewal'
    assert event['is_trial_conversion'] is True
    assert event['transaction_id'] == 'in_fixture_2'
    assert event['price'] == {'amount': '29.99', 'currency': 'USD'}
    assert (event['purchased_at'], event['expires_at']) == ('2025-12-16T00:00:00Z', '2026-01-16T00:00:00Z')
    assert 'custom_transaction_id' not in event


def test_a_later_renewal_is_not_a_trial_conversion():
    invoice = _invoice('subscription_cycle', 2999, PAID_END, PAID_END + 31 * 86400, invoice_id='in_fixture_3')
    subscription = _subscription('active', PAID_END, PAID_END + 31 * 86400)
    event = _one(sw.build_events(_event('invoice.paid', invoice), subscription=subscription))
    assert event['type'] == 'renewal'
    assert 'is_trial_conversion' not in event


def test_yen_has_no_minor_unit():
    invoice = _invoice('subscription_cycle', 4500, TRIAL_END, PAID_END, currency='jpy')
    event = _one(sw.build_events(_event('invoice.paid', invoice), subscription=_subscription('active')))
    assert event['price'] == {'amount': '4500', 'currency': 'JPY'}


@pytest.mark.parametrize(
    'amount,currency,expected',
    [(2999, 'usd', '29.99'), (500, 'jpy', '500'), (29990, 'krw', '29990'), (12345, 'kwd', '12.345'), (0, 'usd', '0')],
)
def test_major_units(amount, currency, expected):
    assert sw.major_units(amount, currency) == expected


def test_cancel_at_period_end_on_and_off():
    canceling = _subscription(
        'active',
        cancel_at_period_end=True,
        cancel_at=TRIAL_END,
        cancellation_details={'reason': 'cancellation_requested'},
    )
    on = _one(
        sw.build_events(
            _event('customer.subscription.updated', canceling, {'cancel_at_period_end': False, 'cancel_at': None})
        )
    )
    assert on['type'] == 'cancellation'
    assert on['cancel_reason'] == 'unsubscribe'
    assert on['expires_at'] == '2025-12-16T00:00:00Z'
    assert 'price' not in on

    off = _one(
        sw.build_events(
            _event(
                'customer.subscription.updated',
                _subscription('active'),
                {'cancel_at_period_end': True, 'cancel_at': TRIAL_END},
            )
        )
    )
    assert off['type'] == 'uncancellation'
    assert 'cancel_reason' not in off


@pytest.mark.parametrize('previous,price,days', [('trialing', _price(), 31), ('active', _price(YEARLY, 'year'), 365)])
def test_failed_renewal_expires_at_the_start_of_the_unpaid_period(previous, price, days):
    end = TRIAL_END + days * 86400
    past_due = _subscription('past_due', TRIAL_END, end, price=price, latest_invoice='in_fixture_2')
    event = _one(sw.build_events(_event('customer.subscription.updated', past_due, {'status': previous})))
    assert event['type'] == 'billing_issue'
    assert event['expires_at'] == event['purchased_at'] == '2025-12-16T00:00:00Z'
    assert event['period_type'] == 'normal'
    assert event['transaction_id'] == 'in_fixture_2'
    assert 'price' not in event


def test_one_stripe_event_with_two_changes_gets_two_distinct_ids():
    both = _subscription('past_due', TRIAL_END, PAID_END, cancel_at_period_end=True)
    built = sw.build_events(
        _event('customer.subscription.updated', both, {'status': 'active', 'cancel_at_period_end': False})
    )
    assert [e['type'] for e in built.events] == ['billing_issue', 'cancellation']
    assert all(e['expires_at'] == e['purchased_at'] for e in built.events)
    assert len({e['event_id'] for e in built.events}) == 2


def test_subscription_end_is_an_expiration():
    ended = _subscription('canceled', TRIAL_END, PAID_END, cancellation_details={'reason': 'payment_failed'})
    event = _one(sw.build_events(_event('customer.subscription.deleted', ended)))
    assert event['type'] == 'expiration'
    assert event['expires_at'] is None
    assert event['cancel_reason'] == 'billing_error'


def test_plan_switch_without_a_charge_is_a_product_change():
    switched = _subscription('active', price=_price(YEARLY, 'year'))
    event = _one(
        sw.build_events(_event('customer.subscription.updated', switched, {'items': {'data': [{'price': _price()}]}}))
    )
    assert event['type'] == 'product_change'
    assert event['product_id'] == 'omi_pro_yearly'
    assert 'price' not in event


def test_plan_switch_that_charges_is_reported_once_by_its_invoice():
    switched = _subscription('active', TRIAL_START, TRIAL_START + 365 * 86400, price=_price(YEARLY, 'year'))
    update = _event(
        'customer.subscription.updated',
        switched,
        {'items': {'data': [{'price': _price()}]}, 'latest_invoice': 'in_fixture_1'},
    )
    assert sw.build_events(update).skipped == 'not_reported'

    invoice = _invoice(
        'subscription_update', 24000, TRIAL_START, TRIAL_START + 365 * 86400, price=_price(YEARLY, 'year')
    )
    invoice['lines']['data'].insert(
        0, {'amount': -2991, 'period': {'start': TRIAL_START, 'end': TRIAL_END}, 'price': _price(), 'proration': True}
    )
    event = _one(sw.build_events(_event('invoice.paid', invoice), subscription=switched))
    assert event['type'] == 'renewal'
    assert event['product_id'] == 'omi_pro_yearly'
    assert event['price'] == {'amount': '240.00', 'currency': 'USD'}
    assert event['expires_at'] == '2026-12-09T00:00:00Z'

    free = _invoice('subscription_update', 0, price=_price(YEARLY, 'year'))
    moved = _one(sw.build_events(_event('invoice.paid', free), subscription=switched))
    assert moved['type'] == 'product_change'
    assert 'price' not in moved


def _refund(amount=2999, refunded=2999, invoice='in_fixture_2'):
    return _event(
        'charge.refunded',
        {
            'id': 'ch_fixture',
            'amount': amount,
            'amount_refunded': refunded,
            'refunded': refunded == amount,
            'currency': 'usd',
            'invoice': invoice,
        },
    )


def test_full_refund_of_the_current_period():
    invoice = _invoice('subscription_cycle', 2999, TRIAL_END, PAID_END, invoice_id='in_fixture_2')
    subscription = _subscription('canceled', TRIAL_END, PAID_END, latest_invoice='in_fixture_2')
    event = _one(sw.build_events(_refund(), subscription=subscription, invoice=invoice))
    assert event['type'] == 'refund'
    assert event['price'] == {'amount': '29.99', 'currency': 'USD'}
    assert event['expires_at'] is None
    assert event['transaction_id'] == 'in_fixture_2'


@pytest.mark.parametrize('status,pending', [('active', False), ('active', True), ('past_due', False)])
def test_full_refund_does_not_permanently_end_a_subscription_that_can_renew(status, pending):
    invoice = _invoice('subscription_cycle', 2999, TRIAL_END, PAID_END, invoice_id='in_fixture_2')
    subscription = _subscription(
        status, TRIAL_END, PAID_END, latest_invoice='in_fixture_2', cancel_at_period_end=pending
    )
    built = sw.build_events(_refund(), subscription=subscription, invoice=invoice)
    assert not built.events and built.skipped == 'not_reported'


def test_refund_excludes_the_tax_the_purchase_never_reported():
    invoice = _invoice(
        'subscription_cycle', 3299, TRIAL_END, PAID_END, invoice_id='in_fixture_2', total_excluding_tax=2999
    )
    subscription = _subscription('canceled', TRIAL_END, PAID_END, latest_invoice='in_fixture_2')
    event = _one(sw.build_events(_refund(3299, 3299), subscription=subscription, invoice=invoice))
    assert event['price']['amount'] == '29.99'


def test_partial_and_older_period_refunds_are_not_reported():
    invoice = _invoice('subscription_cycle', 2999, TRIAL_END, PAID_END, invoice_id='in_fixture_2')
    current = _subscription('active', TRIAL_END, PAID_END, latest_invoice='in_fixture_2')
    assert sw.build_events(_refund(2999, 1000), subscription=current, invoice=invoice).skipped == 'partial_refund'
    assert not sw.is_candidate(_refund(2999, 1000))
    later = _subscription('active', PAID_END, PAID_END + 31 * 86400, latest_invoice='in_fixture_3')
    assert sw.build_events(_refund(), subscription=later, invoice=invoice).skipped == 'refund_not_current_period'


# --- what is not reported -------------------------------------------------------------------


def test_another_plan_is_counted_not_sent_with_a_wrong_product():
    other = _subscription('active', price=_price(OTHER))
    update = _event('customer.subscription.updated', other, {'cancel_at_period_end': True})
    assert sw.build_events(update).skipped == 'unknown_plan'
    invoice = _invoice('subscription_cycle', 1799, TRIAL_END, PAID_END, price=_price(OTHER))
    assert sw.build_events(_event('invoice.paid', invoice), subscription=other).skipped == 'unknown_plan'
    unknown = _subscription('active', price=_price('price_never_seen'))
    assert sw.build_events(_event('customer.subscription.deleted', unknown)).skipped == 'unknown_plan'


def test_an_unusual_billing_interval_is_not_a_known_product():
    quarterly = {'id': MONTHLY, 'recurring': {'interval': 'month', 'interval_count': 3}}
    update = _event('customer.subscription.deleted', _subscription('canceled', price=quarterly))
    assert sw.build_events(update).skipped == 'unknown_plan'


def test_missing_uid_is_not_reported():
    nameless = _subscription('active', metadata=_metadata(uid=None))
    assert sw.build_events(_event('customer.subscription.deleted', nameless)).skipped == 'missing_uid'
    invoice = _invoice(metadata=_metadata(uid=None))
    assert sw.build_events(_event('invoice.paid', invoice), subscription=nameless).skipped == 'missing_uid'
    padded = _subscription('active', metadata=_metadata(uid=' user '))
    assert sw.build_events(_event('customer.subscription.deleted', padded)).skipped == 'missing_uid'


def test_unmarked_subscriptions_are_never_candidates():
    plain = _subscription('active', metadata=_metadata(marked=False))
    update = _event('customer.subscription.updated', plain, {'cancel_at_period_end': True})
    assert not sw.is_candidate(update)
    assert sw.build_events(update).skipped == 'unmarked'
    invoice = _event('invoice.paid', _invoice(metadata=_metadata(marked=False)))
    assert not sw.is_candidate(invoice)
    assert sw.build_events(invoice, subscription=plain).skipped == 'unmarked'
    assert not sw.is_candidate(_event('checkout.session.completed', {'metadata': _metadata()}))
    assert not sw.is_candidate({'type': 'invoice.paid', 'data': None})


def test_events_that_change_nothing_superwall_tracks():
    renamed = _event('customer.subscription.updated', _subscription('active'), {'metadata': {}})
    assert sw.is_candidate(renamed)
    assert sw.build_events(renamed).skipped == 'not_reported'
    manual = _invoice('manual', 500)
    assert (
        sw.build_events(_event('invoice.paid', manual), subscription=_subscription()).skipped == 'unsupported_invoice'
    )


def test_stripe_redelivery_and_replay_build_the_same_event():
    invoice = _invoice('subscription_cycle', 2999, TRIAL_END, PAID_END, invoice_id='in_fixture_2')
    first = sw.build_events(_event('invoice.paid', invoice), subscription=_subscription('active', TRIAL_END, PAID_END))
    # Replayed weeks later: the subscription has moved on, the event has not.
    later = _subscription(
        'canceled', PAID_END, PAID_END + 31 * 86400, latest_invoice='in_fixture_9', cancel_at_period_end=True
    )
    again = sw.build_events(copy.deepcopy(_event('invoice.paid', invoice)), subscription=later)
    assert first.events == again.events
    assert first.events[0]['event_id'] == 'evt_fixture:renewal'


def test_newer_payload_shape_with_nested_subscription_details_and_item_periods():
    invoice = _invoice('subscription_cycle', 2999, TRIAL_END, PAID_END)
    details = invoice.pop('subscription_details')
    invoice.pop('subscription')
    invoice['parent'] = {'subscription_details': {'subscription': SUB, 'metadata': details['metadata']}}
    invoice['lines']['data'][0] = {
        'amount': 2999,
        'period': {'start': TRIAL_END, 'end': PAID_END},
        'pricing': {'price_details': {'price': MONTHLY}},
    }
    subscription = _subscription('active')
    subscription['items']['data'][0] |= {
        'current_period_start': subscription.pop('current_period_start'),
        'current_period_end': subscription.pop('current_period_end'),
    }
    event = _event('invoice.paid', invoice)
    assert sw.is_candidate(event)
    assert sw.needs(event) == (None, SUB)
    assert _one(sw.build_events(event, subscription=subscription))['product_id'] == 'omi_pro_monthly'
    ended = _one(sw.build_events(_event('customer.subscription.deleted', subscription)))
    assert ended['purchased_at'] == '2025-12-09T00:00:00Z'


def test_backfill_can_vouch_for_a_subscription_sold_before_the_marker():
    plain = _subscription('trialing', metadata=_metadata(marked=False))
    invoice = _event('invoice.paid', _invoice(metadata=_metadata(marked=False)))
    assert _one(sw.build_events(invoice, subscription=plain, adopted=True))['type'] == 'initial_purchase'


# --- checkout marker ------------------------------------------------------------------------


def _rule(monkeypatch, **doc):
    key = sw.omi_flags.SUPERWALL_PAYWALL_FLAG_KEY
    rule = sw.omi_flags.FlagRule.from_doc(key, {'active': True, 'rollout_percentage': 100, **doc})
    monkeypatch.setattr(sw.omi_flags, 'snapshot', lambda: sw.omi_flags.Snapshot(1, {key: rule}))


MARKED = {'superwall': '1'}


@pytest.mark.parametrize(
    'uid,platform,superwall_paywall,expected',
    [
        ('enrolled', 'ios', True, MARKED),
        ('enrolled', 'ios', None, MARKED),  # a build from before the field
        ('enrolled', 'ios', False, {}),  # the app's own paywall sold it
        ('enrolled', 'android', True, {}),
        ('enrolled', 'android', None, {}),
        ('enrolled', None, True, {}),  # web checkout, no header
        ('enrolled', None, None, {}),
        ('enrolled', 'web', True, {}),
        ('enrolled', 'macos', None, {}),
        ('enrolled', 'iOS', True, {}),  # the phone's own flag read is exact too
        ('outside', 'ios', True, {}),  # a client cannot mark itself
        ('outside', 'ios', None, {}),
    ],
)
def test_marker_needs_the_rule_the_platform_and_no_denial_from_the_app(
    monkeypatch, uid, platform, superwall_paywall, expected
):
    _rule(monkeypatch, platforms=['ios'], deny_uids=['outside'])
    assert sw.checkout_metadata(uid, platform, superwall_paywall) == expected


@pytest.mark.parametrize('platform,expected', [('ios', MARKED), ('android', MARKED), (None, {}), ('web', {})])
def test_rule_without_a_platform_limit_still_marks_phones_only(monkeypatch, platform, expected):
    _rule(monkeypatch)
    assert sw.checkout_metadata('anyone', platform, None) == expected


def test_no_rule_or_an_inactive_rule_marks_nobody(monkeypatch):
    monkeypatch.setattr(sw.omi_flags, 'snapshot', lambda: sw.omi_flags.Snapshot(1, {}))
    assert sw.checkout_metadata('enrolled', 'ios', True) == {}
    _rule(monkeypatch, active=False)
    assert sw.checkout_metadata('enrolled', 'ios', True) == {}


def test_a_denial_from_the_app_reads_no_flag(monkeypatch):
    def flag_must_not_be_read():
        raise AssertionError('a checkout the app disowned needs no flag read')

    monkeypatch.setattr(sw.omi_flags, 'snapshot', flag_must_not_be_read)
    assert sw.checkout_metadata('enrolled', 'ios', False) == {}


@pytest.mark.parametrize('junk', ['', 'not-a-uuid', CTID + '0', CTID.replace('-', ''), f' {CTID}', 123, ['x'], None])
def test_anything_but_a_uuid_is_not_a_transaction_id(junk):
    assert sw.valid_custom_transaction_id(junk) is None
    assert sw.valid_custom_transaction_id(CTID) == CTID


def test_unreadable_flag_store_marks_nobody(monkeypatch):
    def unreadable():
        raise RuntimeError('flag store down')

    fallbacks = []
    monkeypatch.setattr(sw.omi_flags, 'snapshot', unreadable)
    monkeypatch.setattr(sw, 'record_fallback', lambda **labels: fallbacks.append(labels))
    assert sw.checkout_metadata('enrolled', 'ios', True) == {}
    assert [(f['from_mode'], f['to_mode']) for f in fallbacks] == [('superwall_checkout_marker', 'unmarked')]


# --- reporting: off switches and fail-open ----------------------------------------------------


class _Response:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError('no body')
        return self._body


class _Client:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _accepted(n=1):
    return _Response(200, {'accepted': n, 'rejected': 0, 'results': [{'event_id': 'e', 'status': 'accepted'}] * n})


@pytest.fixture
def reporter(monkeypatch):
    """A configured reporter with a fresh circuit breaker, no real network and no retry delay."""
    monkeypatch.setenv(sw.API_KEY_ENV, 'test-key-not-real')
    monkeypatch.delenv(sw.ENABLED_ENV, raising=False)
    monkeypatch.delenv(sw.STORE_ID_ENV, raising=False)
    monkeypatch.delenv(sw.HOLD_QUEUE_ENV, raising=False)
    sw.get_webhook_circuit_breaker(sw.events_url()).record_success()
    fallbacks, counts = [], []
    monkeypatch.setattr(sw, 'record_fallback', lambda **kw: fallbacks.append(kw))
    monkeypatch.setattr(sw, '_count', lambda outcome, n=1: counts.append((outcome, n)))
    monkeypatch.setattr(sw, 'RETRY_DELAY_SECONDS', 0)

    def use(*outcomes):
        client = _Client(*outcomes)
        monkeypatch.setattr(sw, 'get_webhook_client', lambda: client)
        return client

    return use, fallbacks, counts


_CANCEL = _event(
    'customer.subscription.updated',
    _subscription('active', cancel_at_period_end=True),
    {'cancel_at_period_end': False},
)


def test_accepted_event_is_sent_once_with_the_key_in_the_header_only(reporter):
    use, fallbacks, counts = reporter
    client = use(_accepted())
    asyncio.run(sw.report_stripe_event(_CANCEL))
    ((url, kwargs),) = client.calls
    assert url == 'https://api.superwall.com/v2/custom-stores/62017/events'
    assert kwargs['headers'] == {'Authorization': 'Bearer test-key-not-real'}
    assert [e['type'] for e in kwargs['json']['events']] == ['cancellation']
    assert 'test-key-not-real' not in str(kwargs['json'])
    assert fallbacks == []
    assert ('accepted', 1) in counts


def test_no_api_key_is_a_no_op(reporter, monkeypatch):
    use, fallbacks, counts = reporter
    client = use()
    monkeypatch.delenv(sw.API_KEY_ENV)
    assert not sw.wants(_CANCEL)
    asyncio.run(sw.report_stripe_event(_CANCEL))
    assert client.calls == [] and fallbacks == [] and counts == []


@pytest.mark.parametrize('value', ['false', '0', 'off', 'No'])
def test_the_switch_turns_reporting_off(reporter, monkeypatch, value):
    use, fallbacks, _counts = reporter
    client = use()
    monkeypatch.setenv(sw.ENABLED_ENV, value)
    assert not sw.wants(_CANCEL)
    asyncio.run(sw.report_stripe_event(_CANCEL))
    assert client.calls == [] and fallbacks == []


def test_reporting_follows_the_marker_not_the_live_flag(reporter, monkeypatch):
    use, _fallbacks, _counts = reporter
    client = use(_accepted())

    def flag_must_not_be_read(*_args):
        raise AssertionError('the reporter must not consult the flag')

    monkeypatch.setattr(sw.omi_flags, 'snapshot', flag_must_not_be_read)
    asyncio.run(sw.report_stripe_event(_CANCEL))
    assert len(client.calls) == 1


@pytest.mark.parametrize(
    'failure,reason',
    [
        (httpx.ReadTimeout('slow'), 'timeout'),
        (httpx.ConnectError('down'), 'transport_error'),
        (_Response(503), 'provider_5xx'),
        (_Response(429), 'http_429'),
    ],
)
def test_superwall_down_is_retried_once_then_fails_open(reporter, failure, reason):
    use, fallbacks, counts = reporter
    client = use(failure, failure)
    asyncio.run(sw.report_stripe_event(_CANCEL))  # must not raise
    assert len(client.calls) == 2
    assert [f['reason'] for f in fallbacks] == [reason]
    assert fallbacks[0]['from_mode'] == 'superwall_revenue_event'
    assert ('send_failed', 1) in counts


def test_a_transient_failure_recovers_on_the_retry_with_the_same_body(reporter):
    use, fallbacks, counts = reporter
    client = use(_Response(503), _accepted())
    asyncio.run(sw.report_stripe_event(_CANCEL))
    assert client.calls[0][1]['json'] == client.calls[1][1]['json']
    assert fallbacks == []
    assert ('accepted', 1) in counts


@pytest.mark.parametrize('status', [400, 401, 403, 404, 409])
def test_a_refused_request_is_not_retried(reporter, status):
    use, fallbacks, _counts = reporter
    client = use(_Response(status))
    asyncio.run(sw.report_stripe_event(_CANCEL))
    assert len(client.calls) == 1
    assert [f['reason'] for f in fallbacks] == ['http_error']


def test_a_rejected_event_is_counted_and_logged_without_account_data(reporter, caplog):
    use, fallbacks, counts = reporter
    rejected = {
        'accepted': 0,
        'rejected': 1,
        'results': [
            {
                'event_id': 'evt_fixture:cancellation',
                'status': 'rejected',
                'error': {'code': 'unknown_product', 'message': f'no product for {UID}'},
            }
        ],
    }
    use(_Response(200, rejected))
    with caplog.at_level('ERROR'):
        asyncio.run(sw.report_stripe_event(_CANCEL))
    assert ('rejected', 1) in counts
    assert fallbacks == []
    assert 'unknown_product' in caplog.text
    assert UID not in caplog.text and 'test-key-not-real' not in caplog.text


def test_a_failed_stripe_read_sends_nothing_rather_than_a_guess(reporter, monkeypatch):
    use, fallbacks, counts = reporter
    client = use()

    def stripe_down(event, **kwargs):
        raise RuntimeError('stripe unavailable')

    monkeypatch.setattr(sw, 'read_stripe_context', stripe_down)
    asyncio.run(sw.report_stripe_event(_event('invoice.paid', _invoice())))
    assert client.calls == []
    assert [f['reason'] for f in fallbacks] == ['unavailable']
    assert ('stripe_read_failed', 1) in counts


def test_an_invoice_event_reads_its_subscription_then_reports(reporter, monkeypatch):
    use, _fallbacks, _counts = reporter
    client = use(_accepted())
    monkeypatch.setattr(sw, 'read_stripe_context', lambda event, **kwargs: (_subscription(), None))
    asyncio.run(sw.report_stripe_event(_event('invoice.paid', _invoice())))
    assert [e['type'] for e in client.calls[0][1]['json']['events']] == ['initial_purchase']


def test_an_unexpected_error_never_escapes(reporter, monkeypatch):
    use, fallbacks, counts = reporter
    use()

    def broken(event, **kwargs):
        raise KeyError('bug')

    monkeypatch.setattr(sw, 'build_events', broken)
    asyncio.run(sw.report_stripe_event(_CANCEL))
    assert [f['reason'] for f in fallbacks] == ['other']
    assert ('report_error', 1) in counts
    monkeypatch.setattr(sw, 'is_candidate', broken)
    assert sw.wants(_CANCEL) is False


def test_a_hung_report_is_abandoned_at_its_bound(reporter, monkeypatch):
    use, fallbacks, _counts = reporter
    use()
    monkeypatch.setattr(sw, 'REPORT_SECONDS', 0.01)
    never = asyncio.Event

    async def hang(event):
        await never().wait()

    monkeypatch.setattr(sw, '_report', hang)
    asyncio.run(sw.report_stripe_event(_CANCEL))
    assert [f['reason'] for f in fallbacks] == ['timeout']


def test_an_open_circuit_skips_the_call(reporter):
    use, fallbacks, _counts = reporter
    client = use()
    breaker = sw.get_webhook_circuit_breaker(sw.events_url())
    for _ in range(10):
        breaker.record_failure()
    try:
        asyncio.run(sw.report_stripe_event(_CANCEL))
    finally:
        breaker.record_success()
    assert client.calls == []
    assert [f['reason'] for f in fallbacks] == ['circuit_open']
