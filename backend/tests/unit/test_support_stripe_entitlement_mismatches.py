from __future__ import annotations

from unittest import mock

import pytest

import scripts.support.find_stripe_entitlement_mismatches as scanner


def _stripe_sub(uid: str = "uid-1") -> scanner.StripeSub:
    return scanner.StripeSub(
        uid=uid,
        stripe_subscription_id="sub_1",
        stripe_customer_id="cus_1",
        stripe_status="active",
        expected_plan="pro",
        price_id="price_x",
        current_period_start=0,
        current_period_end=1,
        cancel_at_period_end=False,
    )


def test_firestore_database_resolves_project_and_override(monkeypatch):
    monkeypatch.delenv("FIRESTORE_DATABASE_ID", raising=False)
    assert scanner.firestore_database() == "omi-uc1"
    assert scanner.firestore_database("based-hardware-dev") == "(default)"
    assert scanner.firestore_database("demo-emulator", "staging") == "staging"
    monkeypatch.setenv("FIRESTORE_DATABASE_ID", "(default)")
    with pytest.raises(ValueError, match="requires a named Firestore database"):
        scanner.firestore_database()
    assert scanner.firestore_database("based-hardware", "omi-uc1") == "omi-uc1"

    monkeypatch.setenv("FIRESTORE_DATABASE_ID", "omi-uc1")
    assert scanner.firestore_database() == "omi-uc1"


def test_compare_firestore_targets_the_selected_database(monkeypatch):
    monkeypatch.setenv("FIRESTORE_DATABASE_ID", "omi-uc1")
    client = mock.MagicMock()
    client.collection.return_value.document.return_value.get.return_value.exists = False

    with mock.patch("google.cloud.firestore.Client", return_value=client) as client_ctor:
        mismatches = scanner.compare_firestore("based-hardware", {"uid-1": _stripe_sub()})

    client_ctor.assert_called_once_with(project="based-hardware", database="omi-uc1")
    assert [m.reason for m in mismatches] == ["firestore_user_missing"]


NOW = 1_900_000_000
PERIOD_END = NOW + 100


def _paid_invoice(refunded: int, invoice_id: str = "in_1") -> dict:
    return {
        "id": invoice_id,
        "amount_paid": 26991,
        "subscription": "sub_1",
        "lines": {"data": [{"period": {"end": PERIOD_END}}]},
        "charge": {"id": f"ch_{invoice_id}", "amount": 26991, "amount_refunded": refunded},
    }


def _refunded_stripe(monkeypatch, *, status="canceled", metadata=None, invoices=None, period_end=PERIOD_END):
    """Stripe as the inverse scan reads it: one full refund on sub_1's invoice."""
    invoices = [_paid_invoice(26991)] if invoices is None else invoices
    refund = {"id": "re_1", "charge": {**invoices[0]["charge"], "amount_refunded": 26991, "invoice": invoices[0]}}
    sub = {
        "id": "sub_1",
        "status": status,
        "customer": "cus_1",
        "current_period_end": period_end,
        "metadata": {"uid": "uid-1"} if metadata is None else metadata,
    }
    calls = []

    def stripe_get(api_key, path, params=None, *, version=None):
        calls.append((path, version))
        if path == "refunds":
            return {"data": [refund, dict(refund, id="re_2")], "has_more": False}
        if path == "subscriptions/sub_1":
            return sub
        if path == "invoices":
            return {"data": invoices}
        return {"data": [{"id": "sub_1"}, {"id": "sub_other"}]}

    monkeypatch.setattr(scanner, "stripe_get", stripe_get)
    return calls


def test_inverse_scan_finds_a_canceled_subscription_with_a_fully_refunded_period(monkeypatch):
    calls = _refunded_stripe(monkeypatch)
    found = scanner.find_refunded_canceled_subscriptions("rk_fixture", NOW - 1000, NOW)
    assert [sub["id"] for sub in found] == ["sub_1"]
    # Two refunds on one subscription read it once, on the API version that links charge and invoice.
    assert calls == [
        (path, scanner.REFUND_SCAN_STRIPE_VERSION) for path in ("refunds", "subscriptions/sub_1", "invoices")
    ]


@pytest.mark.parametrize(
    "world",
    [
        {"status": "active"},
        {"period_end": NOW - 1},
        {"metadata": {}},
        {"metadata": {"uid": "uid-1", "app_id": "creator-app"}},
        # A partial refund, and one of two payments for the period left unrefunded.
        {"invoices": [_paid_invoice(26990)]},
        {"invoices": [_paid_invoice(26991), _paid_invoice(0, "in_2")]},
    ],
)
def test_inverse_scan_skips_everything_the_ruling_leaves_alone(monkeypatch, world):
    _refunded_stripe(monkeypatch, **world)
    assert scanner.find_refunded_canceled_subscriptions("rk_fixture", NOW - 1000, NOW) == []


@pytest.mark.parametrize(
    "stored,expected",
    [
        ({"plan": "unlimited_v2", "stripe_subscription_id": "sub_1"}, ["uid-1"]),
        ({"plan": "basic", "stripe_subscription_id": "sub_1"}, []),
        ({"plan": "unlimited_v2", "stripe_subscription_id": "sub_other"}, []),
        (None, []),
    ],
)
def test_inverse_compare_keeps_only_owners_still_served_by_the_refunded_subscription(monkeypatch, stored, expected):
    _refunded_stripe(monkeypatch)
    client = mock.MagicMock()
    snap = client.collection.return_value.document.return_value.get.return_value
    snap.exists = stored is not None
    snap.to_dict.return_value = {"subscription": stored}
    sub = {"id": "sub_1", "customer": "cus_1", "current_period_end": PERIOD_END, "metadata": {"uid": "uid-1"}}

    with mock.patch("google.cloud.firestore.Client", return_value=client):
        affected = scanner.compare_refunded_canceled("based-hardware", "rk_fixture", [sub], database="omi-uc1")

    assert [row.uid for row in affected] == expected
    assert [row.other_active_subscription_ids for row in affected] == [["sub_other"]] * len(expected)
    assert not client.collection.return_value.document.return_value.set.called
    assert not client.collection.return_value.document.return_value.update.called
