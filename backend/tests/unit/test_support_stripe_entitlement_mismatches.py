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
