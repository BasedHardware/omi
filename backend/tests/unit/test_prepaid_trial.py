"""SCA-10460: a durable prepaid claim may stop only the matching verified Pro trial."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import stripe
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.unit.fixtures.subscription_mutation import subscription_locks  # noqa: F401
from tests.unit.test_prepaid_code_redemption import DAY, MONTHLY, NOW, UID, world  # noqa: F401
from tests.unit.test_shopify_prepaid_grants import UID as BUYER, _one_grant, env  # noqa: F401
from models.users import PlanType, Subscription
from routers import redeem_code, users
from utils import prepaid_code_redemption as codes
from utils import prepaid_trial, promotion_redemption
from utils import shopify_prepaid_grants as grants

CODE = 'OMI-TRYBE-ABCD1234'
END = NOW + 7 * DAY


@pytest.fixture
def trial(world, monkeypatch, subscription_locks):
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', MONTHLY['id'])
    monkeypatch.setattr(prepaid_trial, 'enabled', lambda uid: True)
    monkeypatch.setattr(prepaid_trial.auth, 'get_user_from_uid', lambda uid: {'uid': uid, 'email_verified': True})
    monkeypatch.setattr(prepaid_trial, 'stripe', world.stripe)
    monkeypatch.setattr(promotion_redemption, 'stripe', world.stripe)
    world.customer_id = 'cus_owner'
    world.row = Subscription(plan=PlanType.unlimited_v2, current_period_end=END, stripe_subscription_id='sub_trial')
    world.live = {
        'id': 'sub_trial',
        'customer': world.customer_id,
        'status': 'trialing',
        'metadata': {'uid': UID, 'sub_type': 'unlimited'},
        'items': {'data': [{'price': MONTHLY}]},
        'trial_end': END,
        'current_period_end': END,
    }
    world.stripe.existing = [world.live]

    def retrieve(sid):
        return next(sub for sub in world.stripe.existing + world.stripe.created if sub['id'] == sid)

    def stop(sid, **params):
        assert sid == 'sub_trial'
        assert params == {
            'cancel_at': END,
            'proration_behavior': 'none',
            'idempotency_key': f'prepaid-trial-sub_trial-{END}',
        }
        world.live.update(cancel_at=END)
        return world.live

    world.stop = Mock(side_effect=stop)
    world.stripe.Subscription.retrieve = Mock(side_effect=retrieve)
    world.stripe.Subscription.modify = world.stop
    return world


def test_prepaid_trial_code_replay_preserves_term(trial):
    first = codes.redeem_prepaid_code(UID, CODE)
    assert first == codes.redeem_prepaid_code(UID, CODE)
    assert first['ends_at'] == trial.stripe.created[0]['cancel_at']
    assert first['months'] == 12
    assert len(trial.stripe.created) == 1
    assert trial.live['cancel_at'] == END
    trial.stop.assert_called_once()


@pytest.mark.parametrize('path,expected', [('redeem-code', 'applied'), ('prepaid-code/redeem', 'redeemed')])
def test_prepaid_trial_http(trial, monkeypatch, path, expected):
    monkeypatch.setattr(codes.users_db, 'get_user_subscription', lambda uid: trial.row)
    monkeypatch.setattr(codes.prepaid_config, 'enabled_for', lambda uid: True)
    monkeypatch.setattr(redeem_code.auth, '_enforce_rate_limit', lambda *a, **kw: None)
    monkeypatch.setattr(redeem_code.auth, 'check_rate_limit_inline', lambda *a, **kw: None)
    app = FastAPI()
    app.include_router(redeem_code.router)
    app.dependency_overrides[redeem_code.auth.get_current_user_uid] = lambda: UID
    client = TestClient(app)
    response = client.post(f'/v1/payments/{path}', json={'code': CODE})
    assert response.status_code == 200, response.text
    assert response.json()['status'] == expected
    assert trial.live['cancel_at'] == END


def test_prepaid_trial_existing_plan_form_uses_same_claim(trial, monkeypatch):
    monkeypatch.setattr(codes.users_db, 'get_user_subscription', lambda uid: trial.row)
    monkeypatch.setattr(codes.prepaid_config, 'enabled_for', lambda uid: True)
    assert promotion_redemption.redeem_promotion_code(UID, CODE)['status'] == 'applied'
    assert trial.ledger.docs['promo_1']['subscription_id'] == trial.stripe.created[0]['id']
    trial.stop.assert_called_once()


@pytest.mark.parametrize(
    'change',
    [
        {'status': 'active'},
        {'customer': 'cus_else'},
        {'metadata': {'uid': 'other'}},
        {'metadata': {'uid': UID, 'sub_type': 'unlimited', 'app_id': 'x'}},
        {'metadata': {'uid': UID, 'sub_type': 'unlimited', 'prepaid_days': '30'}},
        {'metadata': {'uid': UID, 'sub_type': 'unlimited', 'shopify_order': 'old'}},
        {'schedule': 'sched'},
        {'discounts': ['di_prepaid']},
        {'trial_end': NOW - 1},
        {'items': {'data': [{'price': {'id': 'unrelated'}}]}},
    ],
)
def test_prepaid_trial_ineligible_plan_is_untouched(trial, change):
    trial.live.update(change)
    with pytest.raises(codes.PrepaidCodeError):
        codes.redeem_prepaid_code(UID, CODE)
    trial.stop.assert_not_called()
    assert trial.stripe.created == [] and not trial.ledger.docs


def test_prepaid_trial_unverified_reader(trial, monkeypatch):
    monkeypatch.setattr(prepaid_trial.auth, 'get_user_from_uid', lambda uid: {'uid': uid, 'email_verified': False})
    with pytest.raises(codes.PrepaidCodeError):
        codes.redeem_prepaid_code(UID, CODE)
    trial.stop.assert_not_called()


def test_prepaid_trial_failed_redemption_and_failed_resume_never_cancel(trial):
    trial.stripe.fail_create = stripe.APIConnectionError('unknown')
    for _ in range(2):
        with pytest.raises(codes.PrepaidCodeError) as e:
            codes.redeem_prepaid_code(UID, CODE)
        assert e.value.reason == codes.TRY_AGAIN
    trial.stop.assert_not_called()
    trial.stripe.fail_create = None
    assert codes.redeem_prepaid_code(UID, CODE)['status'] == 'redeemed'
    trial.stop.assert_called_once()


@pytest.mark.parametrize(
    'change', [{'status': 'active'}, {'customer': 'cus_else'}, {'metadata': {'uid': 'other'}}, {'trial_end': END + 1}]
)
def test_prepaid_trial_changes_after_commit_no_cancellation(trial, change, caplog, monkeypatch):
    def commit(pid, sid):
        trial.ledger.set_subscription(pid, sid)
        trial.live.update(change)

    monkeypatch.setattr(codes.redemptions_db, 'set_subscription', commit)
    assert codes.redeem_prepaid_code(UID, CODE)['status'] == 'redeemed'
    trial.stop.assert_not_called()
    assert 'prepaid_trial_recovery' in caplog.text


def test_prepaid_trial_stripe_failure_then_recovery(trial, caplog):
    stop = trial.stop.side_effect
    trial.stop.side_effect = stripe.APIConnectionError('down')
    first = codes.redeem_prepaid_code(UID, CODE)
    assert 'prepaid_trial_recovery' in caplog.text and 'promo_1' in caplog.text and CODE not in caplog.text
    trial.stop.side_effect = stop
    assert codes.redeem_prepaid_code(UID, CODE) == first
    assert trial.live['cancel_at'] == END and len(trial.stripe.created) == 1


@pytest.fixture
def shopify(trial, env):
    trial.live['metadata']['uid'] = BUYER
    env.store.rows[('users', BUYER)].update(stripe_customer_id=trial.customer_id, subscription=trial.row.model_dump())
    return _one_grant(env)


@pytest.mark.parametrize('auto', [True, False])
def test_prepaid_trial_shopify_auto_and_token_share_one_term(auto, shopify, env, trial):
    token, grant_id = shopify
    if auto:
        response = SimpleNamespace(subscription=trial.row)
        assert asyncio.run(users._auto_claim_shopify_grant(BUYER, response))
    first = grants.claim_with_token(BUYER, token)
    assert grants.claim_with_token(BUYER, token) == first
    record = env.store.grants()[grant_id]
    assert record['claim_method'] == ('auto_email' if auto else 'token')
    assert record['ends_at'] - record['claimed_at'] == timedelta(days=30)
    assert env.store.rows[('users', BUYER)]['subscription_promo']['expires_at'] == record['ends_at']
    assert len(env.credits) == 1
    trial.stop.assert_called_once()


def test_prepaid_trial_shopify_failed_claim_does_not_stop(trial, shopify, env):
    token, grant_id = shopify
    env.store.rows[('users', BUYER)]['subscription']['stripe_subscription_id'] = 'replacement'
    with pytest.raises(grants.ClaimError):
        grants.claim_with_token(BUYER, token)
    assert env.store.grants()[grant_id]['status'] == 'unclaimed'
    trial.stop.assert_not_called()


def test_prepaid_trial_auto_claim_retries_only_original_trial(trial, shopify, caplog):
    trial.stop.side_effect = stripe.APIConnectionError('down')
    assert grants.auto_claim_for_user(BUYER)
    assert 'prepaid_trial_recovery' in caplog.text
    trial.stripe.existing = [dict(trial.live, id='sub_new')]
    assert not grants.auto_claim_for_user(BUYER)
    trial.stop.assert_called_once()


def test_prepaid_trial_concurrent_token_and_auto_claim(trial, shopify, monkeypatch):
    token, _ = shopify
    claim = grants.grants_db.claim_grant

    def race(*args, **kwargs):
        with pytest.raises(grants.ClaimError) as error:
            grants.claim_with_token(BUYER, token)
        assert error.value.status_code == 503
        trial.stop.assert_not_called()
        return claim(*args, **kwargs)

    monkeypatch.setattr(grants.grants_db, 'claim_grant', race)
    assert grants.auto_claim_for_user(BUYER)
    trial.stop.assert_called_once()


def test_prepaid_trial_rollback_keeps_access_and_disables_retry(trial, monkeypatch):
    trial.stop.side_effect = stripe.APIConnectionError('timeout')
    first = codes.redeem_prepaid_code(UID, CODE)
    monkeypatch.setattr(prepaid_trial, 'enabled', lambda uid: False)
    assert codes.redeem_prepaid_code(UID, CODE) == first
    assert len(trial.stripe.created) == 1
    trial.stop.assert_called_once()


def test_prepaid_trial_off_refuses_live_plan(trial, monkeypatch):
    monkeypatch.setattr(prepaid_trial, 'enabled', lambda uid: False)
    with pytest.raises(codes.PrepaidCodeError) as e:
        codes.redeem_prepaid_code(UID, CODE)
    assert e.value.reason == codes.HAS_PLAN
    assert not trial.ledger.docs and not trial.stripe.created
    trial.stop.assert_not_called()


def test_prepaid_trial_wrong_code_does_nothing(trial):
    with pytest.raises(codes.PrepaidCodeError):
        codes.redeem_prepaid_code(UID, 'missing')
    assert not trial.ledger.docs and not trial.stripe.created
    trial.stop.assert_not_called()


def test_prepaid_trial_shopify_retry_after_refund_does_nothing(trial, shopify):
    token, grant_id = shopify
    trial.stop.side_effect = stripe.APIConnectionError('timeout')
    grants.claim_with_token(BUYER, token)
    grants.grants_db.revoke_grant(grant_id, refund_id='fixture')
    with pytest.raises(grants.ClaimError):
        grants.claim_with_token(BUYER, token)
    trial.stop.assert_called_once()


def test_prepaid_trial_annual_discount_is_not_a_free_month(trial):
    trial.stripe.promos[0]['coupon'].update(currency='usd', amount_off=7091, percent_off=None, duration='once')
    with pytest.raises(codes.PrepaidCodeError) as error:
        codes.redeem_prepaid_code(UID, CODE)
    assert error.value.reason == codes.NOT_PREPAID
    assert not trial.ledger.docs and not trial.stripe.created
    trial.stop.assert_not_called()
