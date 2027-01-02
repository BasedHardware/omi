"""Hermetic tests for Stripe invoice.paid / invoice.payment_succeeded retry behavior.

Transient errors from stripe.Subscription.retrieve or paid_app during paid-app
entitlement renewal must raise HTTPException(503) so Stripe retries delivery rather
than acknowledging HTTP 200 and silently dropping the renewal.
"""

import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")
os.environ.setdefault("PINECONE_API_KEY", "test-pinecone-key-not-real")

import asyncio
import logging

import pytest
from fastapi import HTTPException

import routers.payment as payment


class _Request:
    @staticmethod
    async def body():
        return b"{}"


def _invoice_event(event_type: str, subscription_id: str | None = "sub_123") -> dict:
    invoice = {"id": "in_123", "status": "paid"}
    if subscription_id is not None:
        invoice["subscription"] = subscription_id
    return {"id": "evt_123", "type": event_type, "data": {"object": invoice}}


@pytest.fixture
def invoice_env(monkeypatch):
    calls = []
    monkeypatch.setattr(payment, "observe_verified_event", lambda event: asyncio.sleep(0))
    monkeypatch.setattr(
        payment.superwall_revenue,
        "wants",
        lambda event: False,
    )

    async def _no_deletion_block(uid, subscription_id):
        return False

    monkeypatch.setattr(payment, "_deletion_webhook_blocks_entitlement", _no_deletion_block)

    async def _no_grace_restore(invoice, subscription):
        calls.append(("grace_restore", invoice.get("id")))

    monkeypatch.setattr(payment, "_restore_paid_cancel_grace", _no_grace_restore)

    def _paid_app(app_id, uid, current_period_end=None):
        calls.append(("paid_app", app_id, uid, current_period_end))

    monkeypatch.setattr(payment, "paid_app", _paid_app)
    return calls


@pytest.mark.parametrize("event_type", ["invoice.paid", "invoice.payment_succeeded"])
@pytest.mark.parametrize(
    "error_factory,expected_type",
    [
        (
            lambda: payment.stripe.error.APIConnectionError("connection reset sk_live_secret user@example.com"),
            "APIConnectionError",
        ),
        (
            lambda: payment.stripe.error.RateLimitError("rate limited sk_live_secret"),
            "RateLimitError",
        ),
        (
            lambda: payment.stripe.error.APIError("stripe 500 secret_token"),
            "APIError",
        ),
        (
            lambda: RuntimeError("unexpected network timeout user@example.com"),
            "RuntimeError",
        ),
    ],
)
def test_subscription_retrieve_failure_raises_503(
    invoice_env, monkeypatch, caplog, event_type, error_factory, expected_type
):
    event = _invoice_event(event_type, "sub_123")
    monkeypatch.setattr(payment.stripe_utils, "parse_event", lambda payload, sig: event)

    def _fail_retrieve(sub_id):
        raise error_factory()

    monkeypatch.setattr(payment.stripe.Subscription, "retrieve", staticmethod(_fail_retrieve))

    with caplog.at_level(logging.ERROR, logger=payment.logger.name):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(payment.stripe_webhook(_Request(), "sig"))

    assert exc_info.value.status_code == 503
    assert expected_type in exc_info.value.detail
    assert "sk_live_secret" not in exc_info.value.detail
    assert "user@example.com" not in exc_info.value.detail
    assert invoice_env == []
    log_text = " ".join(record.getMessage() for record in caplog.records)
    assert "sk_live_secret" not in log_text
    assert "user@example.com" not in log_text
    assert "secret_token" not in log_text


def test_subscription_resource_missing_returns_200_without_paid_app(invoice_env, monkeypatch):
    event = _invoice_event("invoice.paid", "sub_missing")
    monkeypatch.setattr(payment.stripe_utils, "parse_event", lambda payload, sig: event)

    def _missing(sub_id):
        raise payment.stripe.error.InvalidRequestError(
            "No such subscription: sub_missing", param="id", code="resource_missing"
        )

    monkeypatch.setattr(payment.stripe.Subscription, "retrieve", staticmethod(_missing))

    result = asyncio.run(payment.stripe_webhook(_Request(), "sig"))
    assert result == {"status": "success"}
    assert invoice_env == []


@pytest.mark.parametrize("event_type", ["invoice.paid", "invoice.payment_succeeded"])
@pytest.mark.parametrize(
    "error_factory,expected_type",
    [
        (lambda: ConnectionError("redis unreachable redis://secret@host:6379"), "ConnectionError"),
        (lambda: RuntimeError("transient db error user@example.com"), "RuntimeError"),
    ],
)
def test_paid_app_failure_raises_503(invoice_env, monkeypatch, caplog, event_type, error_factory, expected_type):
    event = _invoice_event(event_type, "sub_123")
    monkeypatch.setattr(payment.stripe_utils, "parse_event", lambda payload, sig: event)
    monkeypatch.setattr(
        payment.stripe.Subscription,
        "retrieve",
        staticmethod(
            lambda sub_id: {
                "id": sub_id,
                "metadata": {"app_id": "app_1", "uid": "user_secret_uid"},
                "current_period_end": 1900000000,
            }
        ),
    )

    def _fail_paid_app(app_id, uid, current_period_end=None):
        raise error_factory()

    monkeypatch.setattr(payment, "paid_app", _fail_paid_app)

    with caplog.at_level(logging.ERROR, logger=payment.logger.name):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(payment.stripe_webhook(_Request(), "sig"))

    assert exc_info.value.status_code == 503
    assert expected_type in exc_info.value.detail
    assert "redis://secret" not in exc_info.value.detail
    assert "user@example.com" not in exc_info.value.detail
    assert "user_secret_uid" not in exc_info.value.detail
    log_text = " ".join(record.getMessage() for record in caplog.records)
    assert "redis://secret" not in log_text
    assert "user@example.com" not in log_text
    assert "user_secret_uid" not in log_text


@pytest.mark.parametrize("event_type", ["invoice.paid", "invoice.payment_succeeded"])
def test_successful_renewal_calls_paid_app_and_returns_success(invoice_env, monkeypatch, event_type):
    event = _invoice_event(event_type, "sub_123")
    monkeypatch.setattr(payment.stripe_utils, "parse_event", lambda payload, sig: event)
    monkeypatch.setattr(
        payment.stripe.Subscription,
        "retrieve",
        staticmethod(
            lambda sub_id: {
                "id": sub_id,
                "metadata": {"app_id": "app_abc", "uid": "uid_xyz"},
                "current_period_end": 1950000000,
            }
        ),
    )

    result = asyncio.run(payment.stripe_webhook(_Request(), "sig"))
    assert result == {"status": "success"}
    assert invoice_env == [("paid_app", "app_abc", "uid_xyz", 1950000000)]


@pytest.mark.parametrize(
    "metadata,expects_grace_restore",
    [
        ({"uid": "uid_only"}, True),
        ({"app_id": "app_only"}, False),
        ({}, True),
        (None, True),
    ],
)
def test_non_app_subscription_returns_success_without_paid_app(
    invoice_env, monkeypatch, metadata, expects_grace_restore
):
    event = _invoice_event("invoice.paid", "sub_non_app")
    monkeypatch.setattr(payment.stripe_utils, "parse_event", lambda payload, sig: event)
    monkeypatch.setattr(
        payment.stripe.Subscription,
        "retrieve",
        staticmethod(
            lambda sub_id: {
                "id": sub_id,
                "metadata": metadata,
                "current_period_end": 1950000000,
            }
        ),
    )

    result = asyncio.run(payment.stripe_webhook(_Request(), "sig"))
    assert result == {"status": "success"}
    assert not any(call[0] == "paid_app" for call in invoice_env)
    if expects_grace_restore:
        assert invoice_env == [("grace_restore", "in_123")]
    else:
        assert invoice_env == []


def test_invoice_without_subscription_returns_success(invoice_env, monkeypatch):
    event = _invoice_event("invoice.paid", None)
    monkeypatch.setattr(payment.stripe_utils, "parse_event", lambda payload, sig: event)
    monkeypatch.setattr(
        payment.stripe.Subscription,
        "retrieve",
        staticmethod(lambda sub_id: pytest.fail("Subscription.retrieve should not be called")),
    )

    result = asyncio.run(payment.stripe_webhook(_Request(), "sig"))
    assert result == {"status": "success"}
    assert invoice_env == []


def test_deletion_blocked_user_returns_success_without_paid_app(invoice_env, monkeypatch):
    event = _invoice_event("invoice.paid", "sub_123")
    monkeypatch.setattr(payment.stripe_utils, "parse_event", lambda payload, sig: event)
    monkeypatch.setattr(
        payment.stripe.Subscription,
        "retrieve",
        staticmethod(
            lambda sub_id: {
                "id": sub_id,
                "metadata": {"app_id": "app_abc", "uid": "uid_deleting"},
                "current_period_end": 1950000000,
            }
        ),
    )

    async def _blocked(uid, subscription_id):
        return True

    monkeypatch.setattr(payment, "_deletion_webhook_blocks_entitlement", _blocked)

    result = asyncio.run(payment.stripe_webhook(_Request(), "sig"))
    assert result == {"status": "success", "message": "Account deletion is in progress."}
    assert invoice_env == []
