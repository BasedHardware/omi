"""Server-side assignment, pairing gate and aggregate outcome identity for the annual trial test."""

import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

import routers.payment as payment  # noqa: E402
from routers.payment import CreateCheckoutRequest  # noqa: E402
from utils import product_telemetry  # noqa: E402
from utils import new_owner_offer, omi_flags  # noqa: E402
from utils import onboarding_paywall_tests as tests  # noqa: E402
from utils import pairing_trial_telemetry as telemetry  # noqa: E402

YEARLY = 'price_pairing_trial_yearly_test'
MONTHLY = 'price_pairing_trial_monthly_test'
FREE = new_owner_offer.Reader(plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=True)


def _resolve(*enabled):
    return lambda key, uid: omi_flags.Resolved(enabled=True) if key in enabled else None


def test_pairing_trial_is_a_stable_90_10_account_split():
    arms = [tests.pairing_trial_arm_for(f'pairing-user-{i}') for i in range(10_000)]
    treatment = arms.count(tests.PAIRING_TRIAL_AFTER_PAIRING)
    assert 850 <= treatment <= 1_150
    assert tests.pairing_trial_arm_for('same-account') == tests.pairing_trial_arm_for('same-account')
    assert set(arms) == set(tests.PAIRING_TRIAL_ARMS)


def test_assignment_persists_once_before_pairing_and_reuses_the_stored_arm():
    uid = 'pairing-account'
    record = {}
    writes = []

    def store(field, value):
        writes.append((field, value))
        record[field] = value

    first = tests.assign(
        uid,
        resolve=_resolve(tests.PAIRING_TRIAL_KEY),
        platform='android',
        play_client=False,
        reader=lambda: FREE,
        stored=lambda: dict(record),
        store=store,
        now=None,
    )
    second = tests.assign(
        uid,
        resolve=_resolve(tests.PAIRING_TRIAL_KEY),
        platform='ios',
        play_client=False,
        reader=lambda: pytest.fail('a stored arm must not reread eligibility'),
        stored=lambda: dict(record),
        store=store,
        now=None,
    )

    assert first.pairing_trial == tests.pairing_trial_arm_for(uid)
    assert first.pairing_trial_assigned is True
    assert second.pairing_trial == first.pairing_trial
    assert second.pairing_trial_assigned is False
    assert len(writes) == 1
    assert writes[0][0] == tests.PAIRING_TRIAL_FIELD


@pytest.mark.parametrize(
    'reader, play_client, enabled',
    [
        (new_owner_offer.Reader(False, False, False, True), False, True),
        (new_owner_offer.Reader(True, False, True, True), False, True),
        (new_owner_offer.Reader(True, True, False, True), False, True),
        (FREE, True, True),
        (FREE, False, False),
    ],
)
def test_ineligible_or_disabled_accounts_are_not_assigned(reader, play_client, enabled):
    writes = []
    resolve = _resolve(tests.PAIRING_TRIAL_KEY) if enabled else lambda key, uid: omi_flags.Resolved(enabled=False)
    result = tests.assign(
        'not-eligible',
        resolve=resolve,
        platform='android',
        play_client=play_client,
        reader=lambda: reader,
        stored=lambda: {},
        store=lambda field, value: writes.append((field, value)),
    )
    assert result.pairing_trial is None
    assert writes == []


def _checkout(monkeypatch, stored, *, paired, yearly=True, trial_days=7, pairing_error=None):
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', YEARLY)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', MONTHLY)
    captured = {}

    def create_session(uid, price_id, idempotency_key, **options):
        captured.update(options, price_id=price_id)
        return SimpleNamespace(url='https://checkout.stripe.com/c/pay/cs_test', id='cs_test')

    price_id = YEARLY if yearly else MONTHLY
    with (
        patch.object(payment, 'is_purchasable_price_id', return_value=True),
        patch.object(payment.subscription_utils, 'can_user_make_payment', return_value=(True, '')),
        patch.object(payment.subscription_utils, 'new_buyer_single_plan_violation', return_value=None),
        patch.object(payment, '_try_reactivate_subscription', return_value=None),
        patch.object(payment, 'play_client_refusal', return_value=None),
        patch.object(payment, '_new_buyer_checkout_currency', return_value=None),
        patch.object(payment.users_db, 'get_stripe_customer_id', return_value=None),
        patch.object(payment.play_subscriptions_db, 'is_play_customer', return_value=False),
        patch.object(payment.users_db, 'get_onboarding_paywall_test_arms', return_value=stored),
        patch.object(
            payment.device_pairing_state_db,
            'account_has_successful_pairing',
            side_effect=pairing_error or (lambda uid: paired),
        ) as pairing_read,
        patch.object(payment.stripe_utils, 'create_subscription_checkout_session', side_effect=create_session),
    ):
        result = payment.create_checkout_session_endpoint(
            CreateCheckoutRequest(price_id=price_id, trial_days=trial_days), uid='pairing-account'
        )
    return result, captured, pairing_read


@pytest.mark.parametrize(
    'arm, paired, should_start',
    [
        (tests.PAIRING_TRIAL_CONTROL, False, True),
        (tests.PAIRING_TRIAL_AFTER_PAIRING, False, False),
        (tests.PAIRING_TRIAL_AFTER_PAIRING, True, True),
        (None, False, True),
    ],
)
def test_checkout_starts_annual_trial_only_when_treatment_pairing_is_recorded(monkeypatch, arm, paired, should_start):
    stored = {tests.PAIRING_TRIAL_FIELD: {'arm': arm}} if arm else {}
    if not should_start:
        with pytest.raises(HTTPException) as excinfo:
            _checkout(monkeypatch, stored, paired=paired)
        assert excinfo.value.status_code == 400
        assert excinfo.value.detail == 'trial_requires_device_pairing'
        return

    result, captured, pairing_read = _checkout(monkeypatch, stored, paired=paired)
    assert result['session_id'] == 'cs_test'
    assert captured['trial_period_days'] == 7
    assert pairing_read.call_count == (1 if arm == tests.PAIRING_TRIAL_AFTER_PAIRING else 0)


def test_treatment_fails_closed_when_pairing_cannot_be_verified(monkeypatch):
    stored = {tests.PAIRING_TRIAL_FIELD: {'arm': tests.PAIRING_TRIAL_AFTER_PAIRING}}
    with pytest.raises(HTTPException) as excinfo:
        _checkout(monkeypatch, stored, paired=False, pairing_error=RuntimeError('read failed'))
    assert excinfo.value.status_code == 503
    assert excinfo.value.detail == 'pairing_status_unavailable'


def test_treatment_cannot_skip_pairing_by_requesting_paid_annual_checkout(monkeypatch):
    stored = {tests.PAIRING_TRIAL_FIELD: {'arm': tests.PAIRING_TRIAL_AFTER_PAIRING}}
    with pytest.raises(HTTPException) as excinfo:
        _checkout(monkeypatch, stored, paired=False, trial_days=None)
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == 'trial_requires_device_pairing'

    result, captured, _ = _checkout(monkeypatch, stored, paired=True, trial_days=None)
    assert result['session_id'] == 'cs_test'
    assert captured['trial_period_days'] is None


def test_treatment_does_not_change_monthly_trial_or_paid_checkout(monkeypatch):
    stored = {tests.PAIRING_TRIAL_FIELD: {'arm': tests.PAIRING_TRIAL_AFTER_PAIRING}}
    result, captured, pairing_read = _checkout(monkeypatch, stored, paired=False, yearly=False)
    assert result['session_id'] == 'cs_test'
    assert captured['trial_period_days'] == 7
    pairing_read.assert_not_called()


def test_stored_treatment_stays_gated_after_new_assignment_rule_is_disabled(monkeypatch):
    stored = {tests.PAIRING_TRIAL_FIELD: {'arm': tests.PAIRING_TRIAL_AFTER_PAIRING}}
    with pytest.raises(HTTPException) as excinfo:
        _checkout(monkeypatch, stored, paired=False)
    assert excinfo.value.detail == 'trial_requires_device_pairing'


def test_duplicate_outcome_events_share_a_stable_insert_id(monkeypatch):
    sent = []
    monkeypatch.setattr(telemetry, 'emit_product_event', lambda **event: sent.append(event) or True)
    assert telemetry.record_pairing_trial_outcome('account-1', tests.PAIRING_TRIAL_AFTER_PAIRING, 'trial_started')
    assert telemetry.record_pairing_trial_outcome('account-1', tests.PAIRING_TRIAL_AFTER_PAIRING, 'trial_started')
    assert len(sent) == 2
    assert sent[0]['properties']['$insert_id'] == sent[1]['properties']['$insert_id']
    assert sent[0]['properties']['arm'] == 'after_pairing'
    assert sent[0]['properties']['outcome'] == 'trial_started'
    assert sent[0]['server_assigned'] is True


def test_stripe_previous_price_id_strings_are_recognized(monkeypatch):
    monkeypatch.setattr(tests, 'is_yearly_price', lambda price_id: price_id == YEARLY)
    previous = {'items': {'data': [{'price': YEARLY}]}}
    current = {'items': {'data': [{'price': {'id': MONTHLY}}]}}

    assert tests.is_yearly_subscription(previous)
    assert tests.has_yearly_price(previous)
    assert tests.subscription_price_changed(previous, current)


def test_outcome_events_use_the_backend_server_assigned_experiment_lane(monkeypatch):
    monkeypatch.setenv('K_SERVICE', 'backend')
    monkeypatch.setenv('POSTHOG_EXPERIMENT_CAPTURE_TOKEN', 'phc_experiment')

    assert product_telemetry._capture_project_key(telemetry.PAIRING_TRIAL_OUTCOME_EVENT) is None
    assert (
        product_telemetry._capture_project_key(telemetry.PAIRING_TRIAL_OUTCOME_EVENT, server_assigned=True)
        == 'phc_experiment'
    )
