"""Paid cancellation offer HTTP boundary."""

from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.retention_offer as router
from utils import paid_renewal

URL = '/v1/payments/paid-renewal-offer'
KEY = 'cancel-paid-renewal'
EMPTY = {'experiment': KEY}
QUOTE = paid_renewal.Quote('a' * 64, 'month', 100, 2999, 'usd', 1_800_000_000, 1_802_678_400)
REQUEST = {'quote_id': QUOTE.quote_id}
OFFER = {**EMPTY, 'arm': 'offer', **asdict(QUOTE)}


@pytest.fixture
def routes(monkeypatch):
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = lambda: 'signed_in'
    api = SimpleNamespace(
        client=TestClient(app),
        rule=Mock(return_value=SimpleNamespace(enabled=True)),
        bucket=Mock(return_value=0.10),
        subscription=Mock(return_value=SimpleNamespace(stripe_subscription_id='sub_current')),
        preview=Mock(return_value=QUOTE),
        apply=Mock(return_value=QUOTE),
    )
    monkeypatch.setattr(router.omi_flags, 'resolve', api.rule)
    monkeypatch.setattr(router.omi_flags, 'rollout_hash', api.bucket)
    monkeypatch.setattr(router.users_db, 'get_user_subscription', api.subscription)
    monkeypatch.setattr(paid_renewal, 'quote', api.preview)
    monkeypatch.setattr(paid_renewal, 'accept', api.apply)
    return api


@pytest.mark.parametrize('rule', [None, SimpleNamespace(enabled=False)])
def test_off_is_inert(routes, rule):
    routes.rule.return_value = rule
    assert routes.client.get(URL).json() == EMPTY
    routes.subscription.assert_not_called()
    routes.preview.assert_not_called()


def test_account_assignment_boundary_and_private_terms(routes):
    routes.bucket.return_value = 0.099999
    response = routes.client.get(URL)
    assert response.json() == {**EMPTY, 'arm': 'control', 'plan': 'month'}
    routes.preview.assert_called_once_with('signed_in', 'sub_current')
    routes.rule.assert_called_once_with(KEY, 'signed_in')
    routes.bucket.assert_called_once_with('cancel-paid-renewal-arm', 'signed_in')
    routes.bucket.return_value = 0.10
    response = routes.client.get(URL)
    assert response.json() == OFFER
    assert 'no-store' in response.headers['cache-control']


def test_no_exposure_or_redemption_when_no_subscription(routes):
    routes.subscription.return_value = None
    assert routes.client.get(URL).json() == EMPTY
    assert routes.client.post(URL, json=REQUEST).status_code == 409
    routes.preview.assert_not_called()
    routes.apply.assert_not_called()


@pytest.mark.parametrize('bucket', [0.02, 0.51])
def test_neither_arm_sees_an_ineligible_quote(routes, bucket):
    routes.bucket.return_value = bucket
    routes.preview.return_value = None
    assert routes.client.get(URL).json() == EMPTY
    routes.preview.side_effect = ValueError('private')
    assert routes.client.get(URL).json() == EMPTY


def test_accept_uses_current_subscription_and_checks_switch_inside_redemption(routes):
    assert routes.client.get(URL).json() == OFFER
    routes.subscription.return_value = SimpleNamespace(stripe_subscription_id='sub_new')
    routes.apply.side_effect = ValueError('stale')
    assert routes.client.post(URL, json=REQUEST).status_code == 409
    uid, sub, quote_id, still_enabled = routes.apply.call_args.args
    assert (uid, sub, quote_id) == ('signed_in', 'sub_new', QUOTE.quote_id)
    assert still_enabled()
    routes.bucket.return_value = 0.01
    assert not still_enabled()
    routes.rule.return_value = None
    assert not still_enabled()
    routes.apply.side_effect = None
    # A matching receipt can still be returned after enrollment stops.
    response = routes.client.post(URL, json=REQUEST)
    assert response.json() == OFFER
    assert 'no-store' in response.headers['cache-control']


@pytest.mark.parametrize('field', ['amount', 'plan', 'regular', 'currency', 'due', 'uid', 'subscription_id', 'arm'])
def test_client_cannot_supply_terms_or_account(routes, field):
    assert routes.client.post(URL, json={**REQUEST, field: '1'}).status_code == 422
    routes.apply.assert_not_called()


@pytest.mark.parametrize('bad', ['', 'x' * 64, 'a' * 65, 'b' * 63 + ' '])
def test_malformed_reference_is_refused_without_stripe(routes, bad):
    assert routes.client.post(URL, json={'quote_id': bad}).status_code == 409
    routes.apply.assert_not_called()


def test_no_stripe_error_text_in_client_or_logs(routes, caplog):
    routes.preview.side_effect = routes.apply.side_effect = RuntimeError('private_error_detail')
    for response in (routes.client.get(URL), routes.client.post(URL, json=REQUEST)):
        assert response.status_code == 503
        assert 'private_error_detail' not in response.text
    assert 'private_error_detail' not in caplog.text
