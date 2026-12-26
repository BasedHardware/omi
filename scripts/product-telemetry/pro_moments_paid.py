#!/usr/bin/env python3
"""pro-moments: paid people per person who reached a moment (product/experiments/pro-moments.md).

PostHog says who reached a moment, when and in which arm. Stripe says who paid: `Billing Subscription Started`
is sent once, when the 7-day trial starts, and nothing is sent when the trial turns into a charge. Every paid
invoice carries the account in its subscription's `metadata.uid`. So does a creator's paid app, which also
carries `app_id` and is not Omi Pro. Google Play and Apple sell nothing today.

Read-only, prints counts only: POSTHOG_PERSONAL_API_KEY=... STRIPE_READ_KEY=... pro_moments_paid.py
"""

from __future__ import annotations

import json
import math
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DAY = 86400
PAID_WINDOW = 21 * DAY
TRIAL_WINDOW = 14 * DAY
YOUNG_CHARGE = 30 * DAY
ARMS = ("control", "test")
# Time paid for elsewhere (a prepaid code, a store order) is set up in Stripe as a trial.
PREPAID_MARKERS = ("prepaid_days", "shopify_order", "prepaid_code_redemption")
QUERY = Path(__file__).resolve().parents[2] / "contracts/analytics/consumers/pro-moments.hogql"
ROW_LIMIT = 50000


def _get(url: str, key: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Stripe-Version": "2024-06-20"}
    request = urllib.request.Request(url, headers=headers, data=json.dumps(body).encode() if body else None)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def read_people(key: str) -> list[dict[str, Any]]:
    url = "https://us.posthog.com/api/projects/302298/query/"
    result = _get(url, key, {"query": {"kind": "HogQLQuery", "query": QUERY.read_text(encoding="utf-8")}})
    if len(result["results"]) >= ROW_LIMIT:
        raise SystemExit("more accounts than one query returns: split it before reading the result")
    return [dict(zip(result["columns"], row)) for row in result["results"]]


def read_invoices(key: str, since: int) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"status": "paid", "created[gte]": since, "limit": 100, "expand[]": "data.charge"}
    invoices: list[dict[str, Any]] = []
    while True:
        page = _get(f"https://api.stripe.com/v1/invoices?{urllib.parse.urlencode(params)}", key)
        invoices += page["data"]
        if not page["has_more"]:
            return invoices
        params["starting_after"] = page["data"][-1]["id"]


def _metadata(invoice: dict[str, Any]) -> dict[str, str]:
    return (invoice.get("subscription_details") or {}).get("metadata") or {}


def _paid_at(invoice: dict[str, Any]) -> int:
    """When the money came in; an invoice can be created an hour, or a few retries, earlier."""
    return (invoice.get("status_transitions") or {}).get("paid_at") or invoice["created"]


def count(people: list[dict[str, Any]], invoices: list[dict[str, Any]], now: float) -> dict[str, dict[str, int]]:
    """Per arm. Paid people and trials only among accounts whose window is over; the refund stop sign among all."""
    by_uid: dict[str, list[dict[str, Any]]] = {}
    for invoice in sorted(invoices, key=lambda item: item["created"]):
        uid = _metadata(invoice).get("uid")
        if uid and not _metadata(invoice).get("app_id"):
            by_uid.setdefault(uid, []).append(invoice)
    fields = ("reached", "reached_21_days_ago", "paid", "reached_14_days_ago", "trials")
    fields += ("first_charges", "bad_charges", "disputed_charges", "young_first_charges", "young_bad_charges")
    counts = {arm: dict.fromkeys(fields, 0) for arm in ARMS}
    for person in people:
        arm, reached = counts[person["arm"]], person["reached_at"]
        after = [invoice for invoice in by_uid.get(person["uid"], []) if invoice["created"] >= reached]
        charges = sorted((invoice for invoice in after if invoice["amount_paid"] > 0), key=_paid_at)
        arm["reached"] += 1
        if reached + PAID_WINDOW <= now:
            arm["reached_21_days_ago"] += 1
            arm["paid"] += bool(charges) and _paid_at(charges[0]) < reached + PAID_WINDOW
        if reached + TRIAL_WINDOW <= now:
            arm["reached_14_days_ago"] += 1
            # A trial starts with a subscription's first invoice, over nothing. A code or a discount that
            # brings the first invoice to zero does not: its subtotal is the price, with or without
            # `redeemed_promotion_code_id`.
            arm["trials"] += any(
                invoice["billing_reason"] == "subscription_create"
                and invoice["amount_paid"] == 0
                and invoice["created"] < reached + TRIAL_WINDOW
                and invoice["subtotal"] == 0
                and not any(marker in _metadata(invoice) for marker in PREPAID_MARKERS)
                for invoice in after
            )
        if charges:
            charge = charges[0].get("charge") or {}
            bad = bool(charge.get("amount_refunded") or charge.get("disputed"))
            # Refunds and disputes are still coming in for these, so they have their own baseline.
            young = _paid_at(charges[0]) + YOUNG_CHARGE > now
            arm["first_charges"] += 1
            arm["bad_charges"] += bad
            arm["disputed_charges"] += bool(charge.get("disputed"))
            arm["young_first_charges"] += young
            arm["young_bad_charges"] += young and bad
    return counts


def difference(counts: dict[str, dict[str, int]]) -> tuple[float, float, float] | None:
    """Paid share in `test` minus `control`, with its 95% interval; None before both arms have people."""
    shares, variance = [], 0.0
    for arm in ARMS:
        people, paid = counts[arm]["reached_21_days_ago"], counts[arm]["paid"]
        if not people:
            return None
        share = paid / people
        shares.append(share)
        variance += share * (1 - share) / people
    gap, margin = shares[1] - shares[0], 1.96 * math.sqrt(variance)
    return gap, gap - margin, gap + margin


def main() -> None:
    people = read_people(os.environ["POSTHOG_PERSONAL_API_KEY"])
    if not people:
        raise SystemExit("nobody has reached a moment yet")
    since = min(person["reached_at"] for person in people)
    counts = count(people, read_invoices(os.environ["STRIPE_READ_KEY"], since), time.time())
    for arm in ARMS:
        print(arm, json.dumps(counts[arm]))
    gap = difference(counts)
    if gap:
        print("paid share, test minus control: {:+.2%} (95% {:+.2%} to {:+.2%})".format(*gap))


if __name__ == "__main__":
    main()
