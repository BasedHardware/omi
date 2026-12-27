"""Hermetic payment routes, strict Firestore transactions and synthetic provider responses."""

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import stripe

from database import checkout_intents, stripe_event_ledger, trial_offers as records
from models.users import PlanType, Subscription
from routers import payment, play_billing as play_route
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_checkout_first_subscription import PRICE, UID, checkout  # noqa: F401
from tests.unit.test_play_billing import TOKEN, UID as PLAY_UID, env, resource  # noqa: F401
from utils.observability import trial_offers


def display(**changes):
    return {
        'version': 1,
        'device_reported_tap_at': '2026-01-02T03:04:05.678Z',
        'language': 'en-US',
        'build': '3012',
        'variant': 'control',
        'plan': 'unlimited_v2',
        'interval': 'month',
        'trial_days': 7,
        'amount_minor': 2999,
        'currency': 'usd',
        'price_terms': '7 days free, then US$29.99/month',
        'action': 'Try for US$0.00',
        'renewal_terms': 'Cancel anytime. No fees, no penalties.',
        **changes,
    }


@pytest.fixture
def enabled(monkeypatch):
    store = StrictFirestore()
    monkeypatch.setenv('TRIAL_OFFER_RECORDS_ENABLED', 'true')
    monkeypatch.setenv('TRIAL_OFFER_RETENTION_DAYS', '100')
    monkeypatch.setattr(records, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(trial_offers, 'submit_with_context', lambda executor, fn: fn())
    monkeypatch.setattr(trial_offers, 'record_fallback', MagicMock())
    return store


@pytest.fixture
def buyer(checkout, monkeypatch):
    checkout.stored = Subscription(plan=PlanType.basic)
    checkout.now = int(time.time())
    checkout.create.return_value = SimpleNamespace(
        id='cs_created', status='open', expires_at=checkout.now + 900, url='https://checkout.test/session'
    )
    stripe.Price.retrieve.return_value = stripe.Price.construct_from(
        {'currency': 'usd', 'unit_amount': 2999, 'recurring': {'interval': 'month'}}, 'fake'
    )
    monkeypatch.setattr(payment.paywall_tests, 'monthly_trial_refused', lambda *args, **kwargs: False)
    return checkout


def buy(buyer, **fields):
    result = buyer.client.post('/v1/payments/checkout-session', json={'price_id': PRICE, 'trial_days': 7, **fields})
    assert result.status_code == 200, result.text
    return buyer.create.call_args.kwargs


def complete(buyer, params, monkeypatch):
    buyer.payload.update(
        customer='cus_pending',
        status='trialing',
        discounts=[
            {'coupon': {'duration': 'once', 'amount_off': 500, 'currency': params['currency'], 'name': 'private'}}
        ],
        currency=params['currency'],
        metadata=params['subscription_data']['metadata'],
        trial_start=buyer.now,
        trial_end=buyer.now + 604800,
        current_period_end=buyer.now + 604800,
    )
    buyer.retrieve.side_effect = lambda subscription_id, **kwargs: stripe.Subscription.construct_from(
        buyer.payload, 'fake'
    )
    session = {
        'id': 'cs_created',
        'mode': 'subscription',
        'status': 'complete',
        'payment_status': 'no_payment_required',
        'subscription': buyer.payload['id'],
        'customer': 'cus_pending',
        'currency': params['currency'],
        'amount_total': 0,
        'total_details': {'amount_discount': 0},
        'metadata': params['metadata'],
    }
    preview = MagicMock(
        return_value={
            'currency': params['currency'],
            'subtotal': 2999,
            'total_discount_amounts': [{'amount': 500}],
            'total': 2499,
            'amount_due': 2499,
            'created': buyer.now + 1,
        }
    )
    monkeypatch.setattr(stripe.Invoice, 'create_preview', preview)
    return {'id': 'evt_test', 'type': 'checkout.session.completed', 'created': buyer.now, 'data': {'object': session}}


def test_default_off_and_no_retention_approval(buyer, monkeypatch):
    monkeypatch.delenv('TRIAL_OFFER_RECORDS_ENABLED', raising=False)
    monkeypatch.delenv('TRIAL_OFFER_RETENTION_DAYS', raising=False)
    submit = MagicMock()
    monkeypatch.setattr(trial_offers, 'submit_with_context', submit)
    params = buy(buyer, trial_offer=display())
    assert params['metadata'] == params['subscription_data']['metadata'] | {
        key: params['metadata'][key] for key in ('omi_offer', 'omi_attempt', 'omi_guard_lane')
    }
    monkeypatch.setenv('TRIAL_OFFER_RECORDS_ENABLED', 'true')
    assert trial_offers.receive(display(), UID) is None
    submit.assert_not_called()


@pytest.mark.parametrize(
    'fields',
    [
        {},
        {'trial_offer': 42},
        {'trial_offer': display(version=2)},
        {'trial_offer': display(device_reported_tap_at='')},
        {'trial_offer': display(currency='eur')},
        {'trial_offer': display(uid=UID)},
        {'trial_offer': display(action=UID)},
        {'trial_offer': display(price_terms='somebody@example.test')},
        {'trial_offer': display(name='example')},
    ],
)
def test_old_or_invalid_input_never_rejects_checkout_or_supplies_a_time(enabled, buyer, fields):
    params = buy(buyer, **fields)
    assert 'omi_trial_offer_key' not in params['subscription_data']['metadata']
    assert enabled.rows == {}
    assert trial_offers.record_fallback.call_count == 1
    assert UID not in repr(trial_offers.record_fallback.call_args)


@pytest.mark.parametrize('lane', ['legacy', 'qa'])
def test_verified_completion_preserves_copy_discount_and_earliest_tap_on_replay(enabled, buyer, monkeypatch, lane):
    monkeypatch.setattr(checkout_intents, 'rollout', lambda _: lane)
    before = datetime.now(timezone.utc)
    params = buy(buyer, trial_offer=display())
    metadata = params['subscription_data']['metadata']
    assert {k for k in metadata if k not in params['metadata']} == {
        'omi_trial_offer_version',
        'omi_trial_device_reported_tap_at',
        'omi_trial_offer_key',
    }
    assert metadata['uid'] == UID
    assert metadata['omi_trial_device_reported_tap_at'] == display()['device_reported_tap_at']
    assert metadata['omi_trial_offer_version'].startswith('copy-')
    path = ('trial_offer_records', metadata['omi_trial_offer_key'])
    pending_path, pending = next(iter(enabled.rows.items()))
    assert pending['record_key'] == path[-1]
    assert pending['expires_at'].timestamp() == buyer.now + 900
    assert before <= pending['offer']['server_received_at'] <= datetime.now(timezone.utc)
    assert pending['offer'] == {
        **display(),
        'server_received_at': pending['offer']['server_received_at'],
        'offer_version': metadata['omi_trial_offer_version'],
    }
    assert pending['stripe_submit_message'] == params['custom_text']['submit']['message']
    assert 'payment_key' not in pending and UID not in repr(pending)
    event = complete(buyer, params, monkeypatch)
    monkeypatch.setenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'true')
    ledger = StrictFirestore()
    monkeypatch.setattr(stripe_event_ledger, '_client', lambda client: ledger)
    monkeypatch.setattr(payment, '_handle_stripe_event', AsyncMock(return_value={'status': 'success'}))
    monkeypatch.setattr(payment, 'observe_verified_event', AsyncMock())
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', MagicMock(side_effect=[ValueError(), event, event]))
    assert buyer.client.post('/v1/stripe/webhook', content=b'bad').status_code == 400
    assert enabled.rows[pending_path] == pending
    for _ in range(2):
        assert buyer.client.post('/v1/stripe/webhook', content=b'fixture').status_code == 200
    payment._handle_stripe_event.assert_awaited_once()
    stripe.Invoice.create_preview.assert_called_once_with(subscription=buyer.payload['id'])
    row = enabled.rows[path]
    assert row['offer'] == pending['offer']
    assert pending_path not in enabled.rows
    assert row['stripe_terms']['discounts'][0]['duration'] == 'once'
    assert 'private' not in repr(row)
    assert row['stripe_terms']['checkout_total'] == 0
    assert row['stripe_terms']['next_invoice_preview']['discounts'] == [500]
    assert row['stripe_terms']['next_invoice_preview']['amount_due'] == 2499
    assert 'checkout_key' not in row and 'payment_key' in row
    assert all(value not in repr(row) for value in (UID, 'cus_pending', 'cs_created', buyer.payload['id']))
    assert row['expires_at'].timestamp() == buyer.now + 107 * 86400
    update = {'type': 'customer.subscription.updated', 'data': {'object': buyer.payload}}
    buyer.payload['current_period_end'] += 30 * 86400
    trial_offers.verified_stripe_event(update)
    buyer.payload['current_period_end'] -= 30 * 86400
    trial_offers.verified_stripe_event(update)
    assert enabled.rows[path]['expires_at'].timestamp() == buyer.now + 137 * 86400


@pytest.mark.parametrize(
    'case', ['expired', 'late', 'wrong_session', 'different_customer', 'missing_time', 'zero_time']
)
def test_abandoned_or_unmatched_checkout_is_never_attached(enabled, buyer, monkeypatch, case):
    params = buy(buyer, trial_offer=display())
    event = complete(buyer, params, monkeypatch)
    session = event['data']['object']
    if case == 'expired':
        event['type'] = 'checkout.session.expired'
        session['status'] = 'expired'
    elif case == 'late':
        event['created'] += 901
    elif case == 'wrong_session':
        session['id'] = 'cs_reused'
    elif case == 'different_customer':
        session['customer'] = 'cus_other'
    elif case == 'zero_time':
        event['created'] = 0
    else:
        del event['created']
    trial_offers.verified_stripe_event(event)
    stripe.Invoice.create_preview.assert_not_called()
    if case == 'expired':
        assert not enabled.rows
    else:
        assert 'payment_key' not in next(iter(enabled.rows.values()))


def test_offer_version_tracks_displayed_copy_but_not_tap_time_or_app_build(enabled):
    original = trial_offers.receive(display(), UID)
    later = trial_offers.receive(display(build='3013', device_reported_tap_at='2026-01-03T03:04:05.678Z'), UID)
    changed = trial_offers.receive(display(renewal_terms='Renews monthly until canceled.'), UID)
    assert original['offer_version'] == later['offer_version']
    assert original['offer_version'] != changed['offer_version']


def test_hosted_checkout_keeps_only_the_sdk_configuration_and_stripe_terms(enabled, buyer, monkeypatch):
    info = display(variant='superwall', configuration_build='build-10', paywall='trial', experiment=101, assignment=202)
    for field in ('action', 'price_terms', 'renewal_terms'):
        del info[field]
    assert trial_offers.receive(info, UID) is None
    assert trial_offers.receive(dict(info, action='unverified'), UID, hosted=True) is None
    params = buy(buyer, trial_offer=info, superwall_paywall=True)
    event = complete(buyer, params, monkeypatch)
    trial_offers.verified_stripe_event(event)
    (row,) = enabled.rows.values()
    assert row['offer']['offer_version'].startswith('config-')
    assert row['offer']['assignment'] == 202
    assert row['offer']['configuration_build'] == 'build-10'
    assert row['offer']['device_reported_tap_at'] == info['device_reported_tap_at']
    assert row['stripe_submit_message'] == params['custom_text']['submit']['message']
    assert 'price_terms' not in row['offer'] and 'action' not in row['offer']


def test_provider_collision_recovers_the_original_session_without_relabeling_it(enabled, buyer):
    original = buy(buyer, trial_offer=display())
    first = next(iter(enabled.rows.values()))
    # Simulate a second request that read the same predecessor before the first publish.
    state = buyer.store.rows['users', UID][checkout_intents.CHECKOUT_INTENT_FIELD]
    state.update(session=None, published_at=None, attempt=None)
    winner = stripe.checkout.Session.construct_from(
        {
            'id': 'cs_created',
            'mode': 'subscription',
            'client_reference_id': UID,
            'customer': 'cus_pending',
            'metadata': original['metadata'],
            'status': 'open',
            'expires_at': buyer.now + 900,
            'url': 'https://checkout.test/session',
        },
        'fake',
    )
    buyer.sessions.side_effect = [SimpleNamespace(data=[]), SimpleNamespace(data=[winner])]
    buyer.create.side_effect = stripe.IdempotencyError('winner already created')
    buy(buyer, trial_offer=display(device_reported_tap_at='2026-01-02T03:04:06.678Z'))
    assert list(enabled.rows.values()) == [first]
    assert buyer.create.call_args.kwargs['idempotency_key'] == original['idempotency_key']


def test_other_currency_uses_server_submit_and_provider_totals(enabled, buyer, monkeypatch):
    monkeypatch.setattr(payment, '_new_buyer_checkout_currency', lambda *args: 'gbp')
    monkeypatch.setattr(payment.local_currency, 'retrieve_with_options', lambda _: stripe.Price.retrieve(PRICE))
    monkeypatch.setattr(payment.local_currency, 'option_amount', lambda *args: 2999)
    params = buy(
        buyer, trial_offer=display(currency='gbp', price_terms='7 days free, then £29.99/month'), currency='gbp'
    )
    trial_offers.verified_stripe_event(complete(buyer, params, monkeypatch))
    row = next(iter(enabled.rows.values()))
    assert row['stripe_terms']['currency'] == 'gbp'
    assert row['stripe_submit_message'] == params['custom_text']['submit']['message']
    assert 'GBP' in row['stripe_submit_message']


def test_write_failure_is_counted_without_leaking_input_or_delaying_checkout(enabled, buyer, monkeypatch):
    monkeypatch.setattr(records, 'stage', MagicMock(side_effect=RuntimeError('private')))
    buy(buyer, trial_offer=display())
    assert not enabled.rows
    assert trial_offers.record_fallback.call_args.kwargs['from_mode'] == 'trial_offer_write'
    assert 'private' not in repr(trial_offers.record_fallback.call_args)


def test_queue_failure_does_not_reject_checkout(enabled, buyer, monkeypatch):
    monkeypatch.setattr(trial_offers, 'submit_with_context', MagicMock(side_effect=RuntimeError('private')))
    buy(buyer, trial_offer=display())
    assert not enabled.rows
    assert trial_offers.record_fallback.call_args.kwargs['from_mode'] == 'trial_offer_queue'
    assert 'private' not in repr(trial_offers.record_fallback.call_args)


def test_missing_staged_write_cannot_fabricate_a_record_on_checkout_replay(enabled, buyer, monkeypatch):
    # Simulate an instance stopping after the response, before the optional write.
    submit = MagicMock()
    monkeypatch.setattr(trial_offers, 'submit_with_context', submit)
    params = buy(buyer, trial_offer=display())
    submit.assert_called_once()
    event = complete(buyer, params, monkeypatch)
    trial_offers.verified_stripe_event(event)
    trial_offers.verified_stripe_event(event)
    assert not enabled.rows
    stripe.Invoice.create_preview.assert_not_called()


def test_google_verified_trial_only_and_no_raw_token_or_account(enabled, env):
    started = int(time.time()) - 10
    stamp = datetime.fromtimestamp(started, timezone.utc)
    data = resource(startTime=stamp.isoformat())
    data['lineItems'][0]['offerPhase'] = {'freeTrial': {}}
    env.publisher.resources[TOKEN] = data
    tap = (stamp - timedelta(seconds=3)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    request = play_route.PlayPurchaseRequest(
        purchase_token=TOKEN, product_id='omi_pro', trial_offer=display(device_reported_tap_at=tap)
    )
    assert play_route.verify_play_purchase(request, PLAY_UID).status == 'active'
    assert play_route.verify_play_purchase(request, PLAY_UID).status == 'active'
    assert len(enabled.rows) == 1
    row = next(iter(enabled.rows.values()))
    assert row['offer']['device_reported_tap_at'] == tap
    assert all(field not in repr(enabled.rows) for field in (TOKEN, PLAY_UID, 'stripe', 'purchase_token'))


@pytest.mark.parametrize('case', ['expired', 'unverified', 'old', 'paid', 'restore'])
def test_play_excludes_unrelated_transactions(enabled, env, case):
    data = resource()
    data['lineItems'][0]['offerPhase'] = {'freeTrial': {}} if case != 'paid' else {'basePrice': {}}
    if case == 'expired':
        data['subscriptionState'] = 'SUBSCRIPTION_STATE_EXPIRED'
    if case == 'unverified':
        data['externalAccountIdentifiers']['obfuscatedExternalAccountId'] = 'wrong'
    env.publisher.resources[TOKEN] = data
    start = datetime.fromisoformat(data['startTime'])
    tap = (start - timedelta(seconds=1)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    if case == 'old':
        tap = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    request = play_route.PlayPurchaseRequest(
        purchase_token=TOKEN,
        product_id='omi_pro',
        trial_offer=None if case == 'restore' else display(device_reported_tap_at=tap),
    )
    play_route.verify_play_purchase(request, PLAY_UID)
    assert not enabled.rows
    if case == 'restore':
        assert trial_offers.record_fallback.call_args.kwargs['from_mode'] == 'trial_offer_play_missing'


def test_failed_preview_and_later_redelivery_are_best_effort(enabled, buyer, monkeypatch):
    params = buy(buyer, trial_offer=display())
    event = complete(buyer, params, monkeypatch)
    preview = stripe.Invoice.create_preview
    preview.side_effect = RuntimeError('provider response')
    trial_offers.verified_stripe_event(event)
    assert 'payment_key' not in next(iter(enabled.rows.values()))
    assert trial_offers.record_fallback.call_args.kwargs['from_mode'] == 'trial_offer_stripe'
    assert 'provider response' not in repr(trial_offers.record_fallback.call_args)
    preview.side_effect = None
    trial_offers.verified_stripe_event(event)
    assert 'payment_key' in next(iter(enabled.rows.values()))


def test_store_adapter_only_keeps_omi_copy_for_a_verified_transaction_key(enabled):
    # No native Apple verifier is wired here. Exercise the internal post-verification contract.
    offer = trial_offers.receive(display(), UID)
    end = int(time.time()) + 604800
    trial_offers.verified_store('app_store', '', end, offer)
    trial_offers.verified_store('app_store', 'synthetic-original', end)
    assert not enabled.rows
    trial_offers.verified_store('app_store', 'synthetic-original', end, offer)
    trial_offers.verified_store('app_store', 'synthetic-original', end + 86400, trial_offers.receive(display(), UID))
    assert len(enabled.rows) == 1 and 'synthetic-original' not in repr(enabled.rows)
    row = next(iter(enabled.rows.values()))
    assert set(row) == {'provider', 'offer', 'payment_key', 'expires_at'}
    assert row['offer'] == offer
    assert row['expires_at'].timestamp() == end + 101 * 86400
