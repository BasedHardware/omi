#!/usr/bin/env python3
"""Find users whose Firestore entitlement does not match active Stripe subs.

This is a support/audit script for Stripe webhook eventual-consistency races.
It treats Stripe active/trialing subscriptions with `metadata.uid` and a known paid
price id as source-of-truth, then compares against `users/{uid}` in Firestore.

Usage:
  STRIPE_API_KEY=sk_live_... python scripts/support/find_stripe_entitlement_mismatches.py \
    --project based-hardware --output /tmp/stripe-entitlement-mismatches.json

The script is read-only. It does not repair users.

Inverse check (#26365): ``--refunded-canceled-since YYYY-MM-DD`` lists owners whose stored paid
plan still points at a canceled subscription whose current period was fully refunded on or after
that date. It reads refunds, their subscriptions and the user rows, and writes nothing.

The Firestore target follows ``FIRESTORE_DATABASE_ID`` (``omi-uc1`` after the SCA-6184
single-region cutover). The production project defaults to ``omi-uc1``.
The database it read is recorded in the output so a run can name it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

# Keep the script executable as ``python scripts/support/...`` from backend/.
BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from config.plan_catalog import (  # noqa: E402 - path bootstrap above is intentional
    BILLING_ENV_VAR_PLAN_TYPES,
    PAID_PLAN_IDS,
    RECOGNIZED_STRIPE_PRICE_PLAN_TYPES,
)

from database.firestore_target import PROD_PROJECT, resolve_database_id  # noqa: E402
from utils.refunded_period import charge_fully_refunded, payments_fully_refunded  # noqa: E402

DEFAULT_PRICE_TO_PLAN = {price_id: plan.value for price_id, plan in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items()}
ENV_PRICE_PLAN_KEYS = {env_var: plan.value for env_var, plan in BILLING_ENV_VAR_PLAN_TYPES.items()}
PAID_PLANS = set(PAID_PLAN_IDS)


def firestore_database(project: str = PROD_PROJECT, database: str | None = None) -> str:
    return resolve_database_id(project, database)


@dataclass
class StripeSub:
    uid: str
    stripe_subscription_id: str
    stripe_customer_id: str
    stripe_status: str
    expected_plan: str
    price_id: str
    current_period_start: int | None
    current_period_end: int | None
    cancel_at_period_end: bool
    customer_email: str | None = None


@dataclass
class Mismatch:
    uid: str
    reason: str
    expected_plan: str
    stripe_subscription_id: str
    stripe_customer_id: str
    price_id: str
    customer_email: str | None
    firestore_plan: str | None
    firestore_status: str | None
    firestore_subscription_id: str | None
    firestore_customer_id: str | None
    firestore_exists: bool


def stripe_get(
    api_key: str, path: str, params: dict[str, Any] | None = None, *, version: str | None = None
) -> dict[str, Any]:
    url = f"https://api.stripe.com/v1/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url)
    req.add_header("Authorization", f"Bearer {api_key}")
    if version:
        req.add_header("Stripe-Version", version)
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 support script, fixed host
        return json.load(resp)


def price_to_plan_map() -> dict[str, str]:
    mapping = dict(DEFAULT_PRICE_TO_PLAN)
    for env_key, plan in ENV_PRICE_PLAN_KEYS.items():
        price_id = os.getenv(env_key)
        if price_id:
            mapping[price_id] = plan
    return mapping


def iter_stripe_subscriptions(api_key: str, statuses: list[str]) -> list[dict[str, Any]]:
    subscriptions: list[dict[str, Any]] = []
    for status in statuses:
        params: dict[str, Any] = {"status": status, "limit": 100, "expand[]": "data.customer"}
        while True:
            page = stripe_get(api_key, "subscriptions", params)
            data = page.get("data", [])
            subscriptions.extend(data)
            if not page.get("has_more"):
                break
            params["starting_after"] = data[-1]["id"]
            # Be gentle with Stripe when paging large accounts.
            time.sleep(0.05)
    return subscriptions


def build_stripe_source_of_truth(
    api_key: str, statuses: list[str]
) -> tuple[dict[str, StripeSub], list[dict[str, Any]]]:
    plan_by_price = price_to_plan_map()
    by_uid: dict[str, StripeSub] = {}
    skipped: list[dict[str, Any]] = []

    for sub in iter_stripe_subscriptions(api_key, statuses):
        metadata: dict[str, Any] = cast(dict[str, Any], sub.get("metadata") or {})
        uid: Any = metadata.get("uid")
        items: list[dict[str, Any]] = cast(
            list[dict[str, Any]], cast(dict[str, Any], sub.get("items") or {}).get("data") or []
        )
        price_id: Any = items[0].get("price", {}).get("id") if items else None
        expected_plan: Any = plan_by_price.get(price_id or "")
        if not uid or not expected_plan:
            skipped.append(
                {
                    "subscription_id": sub.get("id"),
                    "status": sub.get("status"),
                    "uid": uid,
                    "price_id": price_id,
                    "reason": "missing_uid_or_unknown_price",
                }
            )
            continue

        customer: Any = sub.get("customer")
        customer_id: Any
        customer_email: Any
        if isinstance(customer, dict):
            customer_dict: dict[str, Any] = cast(dict[str, Any], customer)
            customer_id = customer_dict.get("id")
            customer_email = customer_dict.get("email")
        else:
            customer_id = customer
            customer_email = None

        candidate = StripeSub(
            uid=uid,
            stripe_subscription_id=sub["id"],
            stripe_customer_id=customer_id or "",
            stripe_status=sub.get("status", ""),
            expected_plan=expected_plan,
            price_id=price_id or "",
            current_period_start=sub.get("current_period_start"),
            current_period_end=sub.get("current_period_end"),
            cancel_at_period_end=bool(sub.get("cancel_at_period_end", False)),
            customer_email=customer_email,
        )

        # If Stripe somehow has multiple active paid subs for a uid, keep the one
        # with the furthest period end and let the mismatch report surface the ids.
        existing = by_uid.get(uid)
        if not existing or (candidate.current_period_end or 0) > (existing.current_period_end or 0):
            by_uid[uid] = candidate

    return by_uid, skipped


def compare_firestore(
    project: str, stripe_by_uid: dict[str, StripeSub], *, database: str | None = None
) -> list[Mismatch]:
    from google.cloud import firestore

    db = firestore.Client(project=project, database=firestore_database(project, database))
    mismatches: list[Mismatch] = []

    for uid, stripe_sub in sorted(stripe_by_uid.items()):
        snap: Any = cast(Any, db.collection("users").document(uid).get())  # type: ignore[reportUnknownMemberType]
        if not snap.exists:
            mismatches.append(
                Mismatch(
                    uid=uid,
                    reason="firestore_user_missing",
                    expected_plan=stripe_sub.expected_plan,
                    stripe_subscription_id=stripe_sub.stripe_subscription_id,
                    stripe_customer_id=stripe_sub.stripe_customer_id,
                    price_id=stripe_sub.price_id,
                    customer_email=stripe_sub.customer_email,
                    firestore_plan=None,
                    firestore_status=None,
                    firestore_subscription_id=None,
                    firestore_customer_id=None,
                    firestore_exists=False,
                )
            )
            continue

        data: dict[str, Any] = cast(dict[str, Any], snap.to_dict() or {})
        fs_sub: dict[str, Any] = cast(dict[str, Any], data.get("subscription") or {})
        fs_plan: Any = fs_sub.get("plan")
        fs_status: Any = fs_sub.get("status")
        fs_sub_id: Any = fs_sub.get("stripe_subscription_id")
        fs_customer_id: Any = data.get("stripe_customer_id")

        reasons: list[str] = []

        if fs_plan != stripe_sub.expected_plan:
            reasons.append(f"plan:{fs_plan}->{stripe_sub.expected_plan}")
        if fs_status != "active":
            reasons.append(f"status:{fs_status}->active")
        if fs_sub_id != stripe_sub.stripe_subscription_id:
            reasons.append(f"subscription_id:{fs_sub_id}->{stripe_sub.stripe_subscription_id}")
        if fs_customer_id != stripe_sub.stripe_customer_id:
            reasons.append(f"customer_id:{fs_customer_id}->{stripe_sub.stripe_customer_id}")
        if fs_plan not in PAID_PLANS:
            reasons.append("firestore_not_paid")

        if reasons:
            mismatches.append(
                Mismatch(
                    uid=uid,
                    reason=", ".join(reasons),
                    expected_plan=stripe_sub.expected_plan,
                    stripe_subscription_id=stripe_sub.stripe_subscription_id,
                    stripe_customer_id=stripe_sub.stripe_customer_id,
                    price_id=stripe_sub.price_id,
                    customer_email=stripe_sub.customer_email,
                    firestore_plan=fs_plan,
                    firestore_status=fs_status,
                    firestore_subscription_id=fs_sub_id,
                    firestore_customer_id=fs_customer_id,
                    firestore_exists=True,
                )
            )

    return mismatches


# The backend SDK's pinned API version: a charge carries ``invoice`` and an invoice ``charge``.
REFUND_SCAN_STRIPE_VERSION = "2024-11-20.acacia"


@dataclass
class RefundedGrace:
    uid: str
    stripe_subscription_id: str
    stripe_customer_id: str
    current_period_end: int
    firestore_plan: str
    other_active_subscription_ids: list[str]


def find_refunded_canceled_subscriptions(api_key: str, since: int, now: int) -> list[dict[str, Any]]:
    """Canceled first-party subscriptions still inside a period whose every payment was fully refunded."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    params: dict[str, Any] = {"created[gte]": since, "limit": 100, "expand[]": "data.charge.invoice"}
    while True:
        page = stripe_get(api_key, "refunds", params, version=REFUND_SCAN_STRIPE_VERSION)
        data: list[dict[str, Any]] = page.get("data", [])
        for refund in data:
            charge: Any = refund.get("charge")
            invoice: Any = cast(dict[str, Any], charge).get("invoice") if isinstance(charge, dict) else None
            subscription_id: Any = (
                cast(dict[str, Any], invoice).get("subscription") if isinstance(invoice, dict) else None
            )
            if not isinstance(subscription_id, str) or subscription_id in seen or not charge_fully_refunded(charge):
                continue
            seen.add(subscription_id)
            sub = stripe_get(api_key, f"subscriptions/{subscription_id}", version=REFUND_SCAN_STRIPE_VERSION)
            metadata: dict[str, Any] = cast(dict[str, Any], sub.get("metadata") or {})
            period_end: Any = sub.get("current_period_end")
            if (
                sub.get("status") != "canceled"
                or not metadata.get("uid")
                or metadata.get("app_id")
                or type(period_end) is not int
                or period_end <= now
            ):
                continue
            invoices = stripe_get(
                api_key,
                "invoices",
                {"subscription": subscription_id, "status": "paid", "limit": 100, "expand[]": "data.charge"},
                version=REFUND_SCAN_STRIPE_VERSION,
            )
            if payments_fully_refunded(cast(list[dict[str, Any]], invoices.get("data", [])), period_end):
                found.append(sub)
        if not page.get("has_more") or not data:
            return found
        params["starting_after"] = data[-1]["id"]
        time.sleep(0.05)


def compare_refunded_canceled(
    project: str, api_key: str, subscriptions: list[dict[str, Any]], *, database: str | None = None
) -> list[RefundedGrace]:
    """Keep the subscriptions whose owner's stored paid plan still points at them."""
    from google.cloud import firestore

    db = firestore.Client(project=project, database=firestore_database(project, database))
    affected: list[RefundedGrace] = []
    for sub in subscriptions:
        uid: str = sub["metadata"]["uid"]
        snap: Any = cast(Any, db.collection("users").document(uid).get(["subscription"]))  # type: ignore[reportUnknownMemberType]
        data: dict[str, Any] = cast(dict[str, Any], snap.to_dict() or {}) if snap.exists else {}
        fs_sub: dict[str, Any] = cast(dict[str, Any], data.get("subscription") or {})
        fs_plan: Any = fs_sub.get("plan")
        if fs_plan not in PAID_PLANS or fs_sub.get("stripe_subscription_id") != sub["id"]:
            continue
        customer_id = str(sub.get("customer") or "")
        active = stripe_get(api_key, "subscriptions", {"customer": customer_id, "status": "active", "limit": 100})
        affected.append(
            RefundedGrace(
                uid=uid,
                stripe_subscription_id=sub["id"],
                stripe_customer_id=customer_id,
                current_period_end=sub["current_period_end"],
                firestore_plan=fs_plan,
                other_active_subscription_ids=[row["id"] for row in active.get("data", []) if row["id"] != sub["id"]],
            )
        )
    return affected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=os.getenv("GOOGLE_CLOUD_PROJECT", PROD_PROJECT))
    parser.add_argument("--database")
    parser.add_argument(
        "--statuses", nargs="+", default=["active", "trialing"], help="Stripe subscription statuses to scan"
    )
    parser.add_argument("--output", help="Optional JSON output path")
    parser.add_argument(
        "--include-skipped", action="store_true", help="Include skipped Stripe subs with no uid/unknown price in output"
    )
    parser.add_argument(
        "--refunded-canceled-since",
        type=lambda day: int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()),
        help="Read-only inverse check: refunds from this UTC date whose canceled subscription still serves a paid plan",
    )
    args = parser.parse_args()

    try:
        database = firestore_database(args.project, args.database)
    except ValueError as error:
        parser.error(str(error))

    api_key = os.getenv("STRIPE_API_KEY")
    if not api_key:
        print("STRIPE_API_KEY is required", file=sys.stderr)
        return 2

    if args.refunded_canceled_since is not None:
        refunded = find_refunded_canceled_subscriptions(api_key, args.refunded_canceled_since, int(time.time()))
        affected = compare_refunded_canceled(args.project, api_key, refunded, database=database)
        report = {
            "project": args.project,
            "firestore_database": database,
            "scanned_at": datetime.now(timezone.utc).isoformat(),
            "refunds_since": args.refunded_canceled_since,
            "refunded_canceled_subscription_count": len(refunded),
            "still_paid_count": len(affected),
            "covered_by_another_active_subscription_count": sum(
                1 for row in affected if row.other_active_subscription_ids
            ),
            "still_paid": [asdict(row) for row in affected],
        }
        text = json.dumps(report, indent=2, sort_keys=True)
        if args.output:
            with open(args.output, "w", encoding="utf-8") as f:
                f.write(text + "\n")
        print(
            json.dumps({key: value for key, value in report.items() if key != "still_paid"}, indent=2, sort_keys=True)
        )
        return 1 if affected else 0

    stripe_by_uid, skipped = build_stripe_source_of_truth(api_key, args.statuses)
    mismatches = compare_firestore(args.project, stripe_by_uid, database=database)

    result = {
        "project": args.project,
        "firestore_database": database,
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "stripe_statuses": args.statuses,
        "stripe_paid_uid_count": len(stripe_by_uid),
        "mismatch_count": len(mismatches),
        "mismatches": [asdict(m) for m in mismatches],
    }
    if args.include_skipped:
        result["skipped"] = skipped

    text = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
