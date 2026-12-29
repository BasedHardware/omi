"""The new-owner price window: who may get it, when it opens, when it closes, and the last call."""

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

os.environ.setdefault("BASE_API_URL", "http://localhost:8080")

import utils.stripe as stripe_utils  # noqa: E402
from utils import new_owner_offer as offer  # noqa: E402

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
NEW_OWNER = offer.Reader(plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=True)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv(offer.ENABLED_ENV, 'true')
    monkeypatch.setenv(offer.COUPON_ENV, 'coupon_new_owner')
    monkeypatch.setenv(offer.PRICE_ID_ENV, 'price_pro_year')


def test_a_new_owner_may_be_offered_it():
    assert offer.evaluate(NEW_OWNER, None, NOW).state == offer.STATE_AVAILABLE


@pytest.mark.parametrize(
    'reader, reason',
    [
        (offer.Reader(plan_is_free=False, stripe_customer=True, play_history=False, trial_eligible=False), 'paid'),
        (
            offer.Reader(plan_is_free=True, stripe_customer=True, play_history=False, trial_eligible=False),
            'billing_history',
        ),
        (
            offer.Reader(plan_is_free=True, stripe_customer=False, play_history=True, trial_eligible=False),
            'billing_history',
        ),
        (offer.Reader(plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=False), 'not_new'),
    ],
)
def test_anyone_but_a_new_owner_is_not(reader, reason):
    result = offer.evaluate(reader, None, NOW)
    assert result.state == offer.STATE_UNAVAILABLE
    assert result.reason == reason


def test_off_unless_switched_on_and_configured(monkeypatch):
    monkeypatch.setenv(offer.ENABLED_ENV, 'false')
    assert offer.evaluate(NEW_OWNER, None, NOW).state == offer.STATE_UNAVAILABLE
    monkeypatch.setenv(offer.ENABLED_ENV, 'true')
    monkeypatch.delenv(offer.COUPON_ENV)
    assert offer.evaluate(NEW_OWNER, None, NOW).state == offer.STATE_UNAVAILABLE


def test_start_opens_a_seven_day_window_once():
    stored = {}

    def read():
        return stored.get('record')

    def create(record):
        stored.setdefault('record', record)
        return stored['record']

    first = offer.start(NEW_OWNER, read, create, NOW)
    assert first.state == offer.STATE_OPEN
    assert first.expires_at == NOW + timedelta(days=7)
    # A second phone (or a second close) gets the same date, never a new one.
    later = offer.start(NEW_OWNER, read, create, NOW + timedelta(days=2))
    assert later.expires_at == first.expires_at


def test_a_racing_start_keeps_the_first_window():
    first_window = offer.new_window(NOW - timedelta(hours=1))
    result = offer.start(NEW_OWNER, read_record=lambda: None, create_record=lambda record: first_window, now=NOW)
    assert result.expires_at == first_window['expires_at']


def test_the_window_closes_for_good():
    record = offer.new_window(NOW - timedelta(days=7, seconds=1))
    assert offer.evaluate(NEW_OWNER, record, NOW).state == offer.STATE_EXPIRED
    assert not offer.is_open(NEW_OWNER, record, NOW)
    # Closing the paywall again starts nothing new.
    result = offer.start(NEW_OWNER, lambda: record, lambda new: pytest.fail('must not create'), NOW)
    assert result.state == offer.STATE_EXPIRED


def test_an_open_window_survives_the_switch_turning_off(monkeypatch):
    record = offer.new_window(NOW - timedelta(days=1))
    monkeypatch.setenv(offer.ENABLED_ENV, 'false')
    assert offer.is_open(NEW_OWNER, record, NOW)


def test_paying_closes_it():
    record = offer.new_window(NOW - timedelta(days=1))
    paid = offer.Reader(plan_is_free=False, stripe_customer=True, play_history=False, trial_eligible=False)
    assert offer.evaluate(paid, record, NOW).state == offer.STATE_EXPIRED
    redeemed = {**record, 'redeemed_at': NOW}
    assert offer.evaluate(NEW_OWNER, redeemed, NOW).state == offer.STATE_EXPIRED


def test_the_last_call_goes_once_on_the_last_day():
    closing = offer.new_window(NOW - timedelta(days=6, hours=1))  # 23 hours left
    early = offer.new_window(NOW - timedelta(days=2))
    sent = {**offer.new_window(NOW - timedelta(days=6, hours=2)), 'last_call_sent_at': NOW - timedelta(minutes=5)}
    closed = offer.new_window(NOW - timedelta(days=8))
    due = offer.select_last_calls([('a', closing), ('b', early), ('c', sent), ('d', closed)], NOW)
    assert due == ['a']


def test_only_the_checkout_token_asks_for_the_offer():
    assert offer.is_offer_code(offer.CHECKOUT_TOKEN)
    assert offer.is_offer_code(' New_Owner_Offer ')
    assert not offer.is_offer_code('BFPRO199')
    assert not offer.is_offer_code('')
    assert not offer.is_offer_code(None)


def test_checkout_applies_the_coupon_and_offers_no_code_field():
    """The discount is a coupon the server applies; Checkout never shows a field to type it in."""
    captured = {}

    def create(**params):
        captured.update(params)
        return SimpleNamespace(url='https://checkout.stripe.com/c/pay/cs_test', id='cs_test')

    with (
        patch.object(stripe_utils.stripe.checkout.Session, 'create', side_effect=create),
        patch.object(stripe_utils.stripe.Price, 'retrieve', return_value=SimpleNamespace(currency='usd')),
    ):
        stripe_utils.create_subscription_checkout_session(
            uid='uid_1', price_id='price_pro_year', idempotency_key='idem_1', coupon_id='coupon_new_owner'
        )
    assert captured['discounts'] == [{'coupon': 'coupon_new_owner'}]
    assert 'allow_promotion_codes' not in captured
    assert 'trial_period_days' not in captured.get('subscription_data', {})


def _sweep(records, readers, skip=lambda uid: False):
    calls = []
    sent, failed = offer.send_last_calls(
        records,
        reader_for=lambda uid: readers[uid],
        mark_sent=lambda uid: calls.append(('marked', uid)),
        mark_redeemed=lambda uid: calls.append(('redeemed', uid)),
        send=lambda uid, title, body: calls.append(('push', uid)),
        skip=skip,
        now=NOW,
    )
    return sent, failed, calls


def test_the_sweep_marks_before_it_pushes():
    closing = offer.new_window(NOW - timedelta(days=6, hours=1))
    sent, failed, calls = _sweep([('a', closing)], {'a': NEW_OWNER})
    assert (sent, failed) == (1, 0)
    assert calls == [('marked', 'a'), ('push', 'a')]


def test_the_sweep_skips_a_reader_who_already_bought():
    closing = offer.new_window(NOW - timedelta(days=6, hours=1))
    paid = offer.Reader(plan_is_free=False, stripe_customer=True, play_history=False, trial_eligible=False)
    sent, failed, calls = _sweep([('a', closing)], {'a': paid})
    assert (sent, failed) == (0, 0)
    assert calls == [('redeemed', 'a')]


def test_the_sweep_leaves_out_who_a_mass_send_skips():
    closing = offer.new_window(NOW - timedelta(days=6, hours=1))
    records, readers = [('a', closing), ('b', closing)], {'a': NEW_OWNER, 'b': NEW_OWNER}
    sent, failed, calls = _sweep(records, readers, skip={'a'}.__contains__)
    assert (sent, failed) == (1, 0)
    # Nothing is written either, so a later tick can still send it.
    assert calls == [('marked', 'b'), ('push', 'b')]


def test_one_failed_reader_does_not_stop_the_sweep():
    closing = offer.new_window(NOW - timedelta(days=6, hours=1))

    def reader_for(uid):
        if uid == 'a':
            raise RuntimeError('firestore down')
        return NEW_OWNER

    pushed = []
    sent, failed = offer.send_last_calls(
        [('a', closing), ('b', closing)],
        reader_for=reader_for,
        mark_sent=lambda uid: None,
        mark_redeemed=lambda uid: None,
        send=lambda uid, title, body: pushed.append(uid),
        skip=lambda uid: False,
        now=NOW,
    )
    assert (sent, failed) == (1, 1)
    assert pushed == ['b']


def test_the_last_call_names_both_prices():
    title, body = offer.last_call_message()
    assert title == 'Last day for your new-owner price'
    assert '$199' in body and '$269.91' in body
