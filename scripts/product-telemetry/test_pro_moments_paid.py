import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("pro_moments_paid", Path(__file__).with_name("pro_moments_paid.py"))
paid = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(paid)

DAY = paid.DAY
NOW = 100 * DAY


def _person(uid, arm="test", days_ago=30):
    return {"uid": uid, "arm": arm, "reached_at": NOW - days_ago * DAY}


def _invoice(
    uid, days_ago, amount, reason="subscription_cycle", metadata=None, paid_days_ago=None, subtotal=None, **charge
):
    return {
        "created": NOW - days_ago * DAY,
        "status_transitions": {"paid_at": NOW - (days_ago if paid_days_ago is None else paid_days_ago) * DAY},
        "amount_paid": amount,
        "subtotal": amount if subtotal is None else subtotal,
        "billing_reason": reason,
        "charge": charge or None,
        "subscription_details": {"metadata": {**({"uid": uid} if uid else {}), **(metadata or {})}},
    }


def test_a_trial_is_not_a_payment_and_the_charge_after_it_is():
    invoices = [_invoice("a", 30, 0, "subscription_create"), _invoice("b", 30, 0, "subscription_create")]
    invoices.append(_invoice("a", 23, 26991))
    counts = paid.count([_person("a"), _person("b")], invoices, NOW)["test"]
    assert (counts["reached_21_days_ago"], counts["paid"], counts["trials"]) == (2, 1, 2)


@pytest.mark.parametrize(
    ("days_ago", "reached_days_ago", "expected"),
    [(9.5, 30, 1), (9, 30, 0), (31, 30, 0)],
    ids=["within 21 days", "on day 21", "before the moment"],
)
def test_only_a_charge_in_the_21_days_after_the_moment_counts(days_ago, reached_days_ago, expected):
    counts = paid.count([_person("a", days_ago=reached_days_ago)], [_invoice("a", days_ago, 2999)], NOW)
    assert counts["test"]["paid"] == expected


def test_a_creators_paid_app_is_not_omi_pro():
    app = {"app_id": "some-app"}
    invoices = [_invoice("a", 25, 999, metadata=app, disputed=True), _invoice("b", 25, 999, metadata=app)]
    counts = paid.count([_person("a"), _person("b")], [*invoices, _invoice("b", 22, 2999)], NOW)["test"]
    assert (counts["paid"], counts["first_charges"], counts["bad_charges"]) == (1, 1, 0)
    trial = _invoice("a", 29, 0, "subscription_create", metadata=app)
    assert paid.count([_person("a")], [trial], NOW)["test"]["trials"] == 0


@pytest.mark.parametrize("metadata", [{"redeemed_promotion_code_id": "promo_1"}, {}], ids=["code", "discount"])
def test_a_first_invoice_brought_to_zero_is_not_a_trial_start(metadata):
    free = _invoice("a", 29, 0, "subscription_create", metadata=metadata, subtotal=2999)
    people = [_person("a"), _person("b")]
    assert paid.count(people, [free, _invoice("b", 29, 0, "subscription_create")], NOW)["test"]["trials"] == 1


@pytest.mark.parametrize("marker", ["prepaid_days", "shopify_order", "prepaid_code_redemption"])
def test_a_prepaid_term_is_not_a_trial_start_and_a_charge_on_it_still_counts(marker):
    prepaid = {marker: "1"}
    invoices = [
        _invoice("a", 29, 0, "subscription_create", metadata=prepaid),
        _invoice("a", 22, 2999, metadata=prepaid),
    ]
    counts = paid.count([_person("a"), _person("b")], [*invoices, _invoice("b", 29, 0, "subscription_create")], NOW)
    assert (counts["test"]["trials"], counts["test"]["paid"], counts["test"]["first_charges"]) == (1, 1, 1)


@pytest.mark.parametrize(("paid_days_ago", "expected"), [(9.1, 1), (8.9, 0)], ids=["paid in time", "paid too late"])
def test_the_21_days_end_at_the_payment_not_at_the_invoice(paid_days_ago, expected):
    invoice = _invoice("a", 9.5, 2999, paid_days_ago=paid_days_ago)
    assert paid.count([_person("a")], [invoice], NOW)["test"]["paid"] == expected


def test_accounts_whose_window_is_open_wait_and_a_person_counts_once():
    people = [_person("early", "control", 20), _person("twice", "control", 60)]
    invoices = [_invoice("early", 5, 2999), _invoice("twice", 53, 2999), _invoice("twice", 50, 2999)]
    counts = paid.count(people, [*invoices, _invoice(None, 50, 2999)], NOW)["control"]
    assert (counts["reached"], counts["reached_21_days_ago"], counts["paid"]) == (2, 1, 1)


def test_refund_stop_sign_reads_first_charges_and_keeps_the_young_ones_apart():
    invoices = [
        _invoice("a", 20, 2999, amount_refunded=2999),
        _invoice("b", 20, 2999, disputed=True),
        _invoice("c", 40, 2999, amount_refunded=0),
        _invoice("c", 10, 2999, amount_refunded=2999),
        _invoice("d", 31, 2999, amount_refunded=2999),
    ]
    people = [_person("a"), _person("b"), _person("c", days_ago=45), _person("d", days_ago=45)]
    counts = paid.count(people, invoices, NOW)["test"]
    assert (counts["first_charges"], counts["bad_charges"], counts["disputed_charges"]) == (4, 3, 1)
    assert (counts["young_first_charges"], counts["young_bad_charges"]) == (2, 2)


def test_difference_needs_both_arms():
    counts = paid.count([_person("a")], [], NOW)
    assert paid.difference(counts) is None
    counts["test"].update(reached_21_days_ago=1000, paid=30)
    counts["control"].update(reached_21_days_ago=100, paid=2)
    gap, low, high = paid.difference(counts)
    assert gap == pytest.approx(0.01) and low < 0 < high
