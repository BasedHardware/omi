#!/usr/bin/env python3
"""Live Stripe read-only: subscriptions -> paying subs, trialing subs, MRR and ARPU by plan,
plus daily processing fees from balance transactions.

Cash is a UTC snapshot. A later pull fills trial/prepaid fields for settled days
without replacing their cash book.

Rules baked in:
  * price_id -> plan_id comes from backend/config/plan_catalog.json (prod prices only).
  * trialing subscriptions count in `trialing_subs` and contribute $0 MRR.
  * coupons are applied (percent_off then amount_off).
  * subscriptions carrying metadata.app_id are marketplace app subscriptions, not Omi plans.
  * yearly/weekly/daily intervals are normalised to a monthly figure.
  * amounts are minor units scaled by the price's currency: zero-decimal currencies
    (JPY, KRW, ...) are NOT divided by 100 (docs.stripe.com/currencies#zero-decimal).
  * `mrr_usd` is USD only. A non-USD price is never booked as dollars (no implicit
    FX): its subscription still counts as a paying customer, its native monthly
    amount is reported per currency in the artifact, and `non_usd_paying_subs`
    tells the wall how many payers the USD figure leaves out.
  * `paying_subs` counts a customer once per plan, never per subscription item;
    `paying_customers` is the distinct paying-customer count across plans.
The API key is read from the omi-stripe skill env and never printed or written.

The fee leg refreshes the trailing 90 posted UTC days ending at --end into
`stripe_fee_daily.json`: per day the sum of the API's signed `fee` across ALL
balance-transaction types, the gross charge volume, the row count, and how many
rows were non-USD (counted, never summed: no implicit FX). Only aggregates are
persisted. Fee semantics follow the documented contract (see `fee_minor`).
For subscription charges the pull reaches back a further RECOGNITION_HISTORY_DAYS
(366) so `subscription_fee_recognized_usd` can spread each fee over the billing
period it paid for (David 2026-12-04); those earlier rows never enter the cash columns.
A monthly Stripe Billing fee (posted on the 1st for the month before) is spread over a
cycle of the same length from its posting day, so it never lands on one day.

A restricted key without balance-transaction read scope gets 401/403 here. That is
an UNAVAILABLE state, never a guess: the artifact is written with
status=skipped/permission_unavailable, the subscription book is unaffected, and
the pull exits 0 so the daily job keeps running. The exact scope needed: Read on
the "Balance" category (endpoint GET /v1/balance_transactions). Other HTTP or
shape failures also skip (reason=error) rather than fail the whole pull.
"""

from __future__ import annotations

import argparse
import base64
import collections
import datetime as dt
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import auth_http  # noqa: E402
from finops_uid import uid_hash  # noqa: E402

CATALOG = HERE.parent.parent / "config" / "plan_catalog.json"
ENV = pathlib.Path.home() / ".hermes/skills/omi/omi-stripe/references/.env"
COUNTED_STATUSES = ("active", "trialing", "past_due")
FEE_FILE = "stripe_fee_daily.json"
FEE_WINDOW_DAYS = 90
FEE_MAX_PAGES = 2000
TRIAL_FILE = "trial_conversion_daily.json"
# Per-user trial windows for unit_cost_user_day.trial: hashed uid + Stripe trial bounds only.
TRIAL_WINDOWS_FILE = "stripe_trial_windows.json"
# First UTC day with a live daily plan_revenue_daily snapshot (pre-Nov 8 was backfilled).
TRIAL_SERIES_START = "2026-11-08"
TRIAL_STANDARD_MAX_DAYS = 31
TRIAL_COHORT_LOOKBACK_DAYS = 60
TRIAL_FOLLOW_UP_DAYS = 7
TRIAL_CREATION_LOOKBACK_DAYS = 120
TRIAL_DAYS_PER_MONTH = 30.44
# Generated from the private prepaid_basis.PREPAID_PRICE_FACTOR (2026-12-26).
PREPAID_PRICE_FACTOR = 0.8694053071048792
# Profit basis 2026-12-18.1 (David Zhang 2026-12-18; omi-workspace infra/finops/margin/prepaid_basis.py
# is the reference): prepaid terms are revenue and trial conversion is organic.
# Stripe coupon ids of the Shopify prepaid year (config/prepaid_year.py COUPON_IDS).
SHOPIFY_YEAR_COUPONS = frozenset({"omi_shopify_pro_year_20261102"})
# A term paid in the shop or a Support prepaid-term restoration (utils/cancel_grace.py rule 3).
PREPAID_MARKERS = ("shopify_order", "prepaid_days")
PREPAID_CODE_MARKER = "prepaid_code_redemption"  # config/prepaid_code_redeem.py SUBSCRIPTION_MARKER
# A subscription fee is recognized over the billing period its charge paid for
# (David 2026-12-04: the same basis as MRR, so an annual plan's upfront fee is
# not booked against one day of revenue). An annual period that started up to a
# year before the window still lands slices inside it, so the fee pull reaches
# back this far for subscription charges only.
RECOGNITION_HISTORY_DAYS = 366
# Charges created before this UTC day keep cash timing. spend_daily days before the
# rollout's restated window already hold those fees on their charge day; spreading
# them as well would count them twice in any sum across the boundary. The rollout's
# spend backfill must start on or before this day (panel F1, 2026-12-04).
RECOGNITION_FROM = "2026-10-15"
# Standalone monthly Stripe Billing fees posted before this UTC day keep cash timing:
# their posting days (e.g. 2026-12-01) already settled full cash in spend_daily, so
# spreading them forward on a daily run would double-count them over the next cycle.
BILLING_RECOGNITION_FROM = "2027-01-01"
MAX_PERIOD_DAYS = 400  # longer than any plan interval: a wider period is booked on its charge day
# Stripe Billing bills its own usage fee once per cycle (monthly), as a standalone
# `stripe_fee` row posted after the cycle closes (on the 1st for a calendar month), whose
# description names the cycle. A cycle longer than this is not the monthly Billing fee:
# it stays on its posting day.
BILLING_FEE_MAX_PERIOD_DAYS = 31
SCOPE_HINT = (
    "Stripe fee line unavailable: the restricted key lacks read access to balance "
    "transactions. Grant Read on the 'Balance' category (GET /v1/balance_transactions) "
    "to the finops Stripe key."
)


class FeeUnavailable(RuntimeError):
    """Bounded message only; never contains an HTTP body or the key."""


# Stripe's zero-decimal currencies: `unit_amount` is already in major units
# (https://docs.stripe.com/currencies#zero-decimal). Three-decimal currencies
# use thousandths (https://docs.stripe.com/currencies#three-decimal). Every
# other supported currency is in hundredths.
ZERO_DECIMAL_CURRENCIES = frozenset("bif clp djf gnf jpy kmf krw mga pyg rwf vnd vuv xaf xof xpf".split())
THREE_DECIMAL_CURRENCIES = frozenset("bhd jod kwd omr".split())
# Real-world zero-decimal currencies Stripe still represents with two decimals
# for backward compatibility — the decimal part is always `00` ("Special
# cases", https://docs.stripe.com/currencies#special-cases): "UGX transitioned
# to a zero-decimal currency, but backwards compatibility requires you to
# represent it as a two-decimal value ... to charge 5 UGX, provide an `amount`
# value of `500`", and identically for ISK. HUF and TWD's special cases are
# payout divisibility only — charges stay two-decimal, the default below.
TWO_DECIMAL_COMPAT_CURRENCIES = frozenset("isk ugx".split())


def currency_divisor(currency: str | None) -> int:
    code = (currency or "usd").lower()
    if code in TWO_DECIMAL_COMPAT_CURRENCIES:
        return 100
    if code in ZERO_DECIMAL_CURRENCIES:
        return 1
    if code in THREE_DECIMAL_CURRENCIES:
        return 1000
    return 100


def major_units(minor, currency: str | None) -> float:
    """Minor-unit integer -> major units in the SAME currency; never an FX step."""
    return (minor or 0) / currency_divisor(currency)


def auth_header() -> str:
    key = ""
    if os.environ.get("FINOPS_AUTH") == "cloudrun":
        sys.path.insert(0, str(HERE))
        from cloudrun import secret

        key = secret("stripe")
    else:
        for line in ENV.read_text().splitlines():
            if line.startswith("STRIPE_READ_API_KEY="):
                key = line.split("=", 1)[1].strip().strip("\"'")
    if not key:
        raise SystemExit("no STRIPE_READ_API_KEY in %s" % ENV)
    return "Basic " + base64.b64encode((key + ":").encode()).decode()


def monthly_amount(price: dict, qty: int) -> float:
    """Monthly figure in the price's OWN currency (major units)."""
    amt = major_units(price.get("unit_amount"), price.get("currency")) * qty
    rec = price.get("recurring") or {}
    iv, ic = rec.get("interval"), rec.get("interval_count") or 1
    if iv == "month":
        return amt / ic
    if iv == "year":
        return amt / (12 * ic)
    if iv == "week":
        return amt * (4.33 / ic)
    if iv == "day":
        return amt * 30 / ic
    return 0.0


def apply_coupon(monthly: float, sub: dict, price: dict | None = None) -> float:
    disc = sub.get("discount") or {}
    c = disc.get("coupon") or {}
    if c.get("percent_off"):
        return monthly * (1 - c["percent_off"] / 100)
    if c.get("amount_off"):
        # amount_off is minor units of the coupon's currency (same scale rule).
        discount = major_units(c["amount_off"], c.get("currency"))
        recurring = (price or {}).get("recurring") or {}
        if recurring.get("interval") == "year":
            discount /= 12 * (recurring.get("interval_count") or 1)
        return max(0.0, monthly - discount)
    return monthly


def fee_page(get, params: dict) -> dict:
    """One balance-transaction page, with the scope/transport errors classified."""
    try:
        return get("/balance_transactions", **params)
    except SystemExit:
        raise FeeUnavailable("stripe redirect refused") from None
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise PermissionError("stripe balance-transaction permission unavailable") from None
        raise FeeUnavailable("stripe fees HTTP %d" % error.code) from None
    except (OSError, ValueError):
        raise FeeUnavailable("stripe fees transport/JSON failure") from None


def pull_fees(get, raw: pathlib.Path, end: str) -> None:
    """Refresh the trailing FEE_WINDOW_DAYS ending at --end (inclusive) into aggregates.

    Skips (permission, transport, shape) never fail the pull and never publish a
    guessed number: the artifact carries status=skipped with the reason.
    """
    path = raw / FEE_FILE
    path.unlink(missing_ok=True)  # a skipped refresh must not reuse a prior artifact
    end_day = dt.date.fromisoformat(end)
    start_day = end_day - dt.timedelta(days=FEE_WINDOW_DAYS - 1)
    window = [(start_day + dt.timedelta(days=i)).isoformat() for i in range((end_day - start_day).days + 1)]
    try:
        rows, split = split_fees(get, window)
    except PermissionError:
        sys.stderr.write("WARNING: %s\n" % SCOPE_HINT)
        path.write_text(json.dumps({"status": "skipped", "reason": "permission_unavailable"}))
        return
    except FeeUnavailable as error:
        sys.stderr.write("WARNING: Stripe fee line skipped: %s\n" % error)
        path.write_text(json.dumps({"status": "skipped", "reason": "error"}))
        return
    path.write_text(
        json.dumps({"status": "ready", "start": window[0], "end": window[-1], "split": split, "rows": rows}, indent=1)
    )
    month = sum(r["fee_usd"] for r in rows[-30:])
    sub = sum(r.get("subscription_fee_usd") or 0 for r in rows[-30:])
    sys.stderr.write(
        "Stripe fees %s..%s: last-30-posted-days net $%.2f, subscription $%.2f (split=%s)\n"
        % (window[0], window[-1], month, sub, split)
    )


def fee_minor(txn: dict) -> int:
    """Fee minor units for one balance transaction, per the documented contract
    (https://docs.stripe.com/api/balance_transactions/object):

      fee          "Fees (in the smallest currency unit) paid for this
                    transaction. Represented as a positive integer when
                    assessed."
      fee_details  "Detailed breakdown of fees (in the smallest currency unit)
                    paid for this transaction."
      amount       "A positive value represents funds charged to another party,
                    and a negative value represents funds sent to another
                    party."

    The funds direction lives in `amount`, not the fee sign, so a refund is
    NOT assumed to carry a negative fee: the API's own documented example of a
    funds-out transaction (a transfer) carries `fee: 0` with empty
    `fee_details`. A refunded or returned fee is counted only when Stripe
    represents it explicitly — a row with a non-zero `fee` is taken with its
    own sign, whatever the transaction type. When `fee_details` is present it
    is the authority: a row whose breakdown does not sum to `fee` is a shape
    failure, never a guessed number.
    """
    fee = int(txn.get("fee") or 0)
    details = txn.get("fee_details")
    if details:
        breakdown = sum(int(d.get("amount") or 0) for d in details)
        if breakdown != fee:
            raise FeeUnavailable("stripe fee_details does not sum to fee")
    return fee


# Pinned for the fee leg only, so `charge.invoice` keeps its documented meaning
# (the pre-2025-03-31 "basil" shape) whatever the account's default version is.
FEE_STRIPE_VERSION = "2024-10-28.acacia"


INVOICE_LOOKBACK_DAYS = 60  # an invoice can be finalized weeks before its (dunning) charge succeeds
# Stripe bills these on their own balance transactions: `fee` is 0 and the cost is the debit.
STANDALONE_FEE_TYPES = {"stripe_fee", "stripe_fx_fee", "tax_fee"}


def standalone_fee_minor(txn: dict) -> int:
    """A standalone Stripe fee row (Billing, Radar, Tax, FX ...): its cost is the balance
    debit, -amount; a credit (positive amount) returns the fee. Zero for every other row."""
    if txn.get("type") not in STANDALONE_FEE_TYPES or int(txn.get("fee") or 0):
        return 0
    return -int(txn.get("amount") or 0)


def invoice_period(invoice: dict) -> tuple[str, int] | None:
    """The billing period an invoice paid for: (first UTC day, days), from its line
    periods (min start, max end). The invoice's own period_start/period_end describe
    the previous cycle's usage, not the service bought, so they are not used. None
    when no line carries a usable period; the fee then stays on its charge day."""
    lines = (invoice.get("lines") or {}).get("data") or []
    starts, ends = [], []
    for line in lines:
        period = line.get("period") or {}
        if period.get("start") is not None and period.get("end") is not None:
            starts.append(int(period["start"]))
            ends.append(int(period["end"]))
    if not starts:
        return None
    first = dt.datetime.fromtimestamp(min(starts), dt.timezone.utc).date()
    last = dt.datetime.fromtimestamp(max(ends), dt.timezone.utc).date()
    span = (last - first).days
    if span > MAX_PERIOD_DAYS:
        return None  # not a plan interval (a custom or backdated invoice): book on the charge day
    return first.isoformat(), max(1, span)


def invoice_charges(get, window: list[str], history_days: int = 0) -> dict[str, tuple[str, int] | None]:
    """Charge ids that paid an invoice (Stripe Billing collects every subscription period
    through one), mapped to the billing period each paid for (`invoice_period`), for
    invoices created from INVOICE_LOOKBACK_DAYS (plus `history_days`) before the window."""
    start = dt.datetime.fromisoformat(window[0] + "T00:00:00+00:00") - dt.timedelta(
        days=INVOICE_LOOKBACK_DAYS + history_days
    )
    end_excl = dt.datetime.fromisoformat(window[-1] + "T00:00:00+00:00") + dt.timedelta(days=1)
    charges, starting = {}, None
    for _ in range(FEE_MAX_PAGES):
        params = {
            "limit": 100,
            "status": "paid",
            "created[gte]": int(start.timestamp()),
            "created[lt]": int(end_excl.timestamp()),
            "_stripe_version": FEE_STRIPE_VERSION,
        }
        if starting:
            params["starting_after"] = starting
        try:
            page = get("/invoices", **params)
        except SystemExit:
            raise FeeUnavailable("stripe redirect refused") from None
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise PermissionError("stripe invoice permission unavailable") from None
            raise FeeUnavailable("stripe invoices HTTP %d" % error.code) from None
        except (OSError, ValueError):
            raise FeeUnavailable("stripe invoices transport/JSON failure") from None
        try:
            data = page["data"]
            for invoice in data:
                charge = invoice.get("charge")
                charge = charge.get("id") if isinstance(charge, dict) else charge
                if charge:
                    charges[charge] = invoice_period(invoice)
            if not page.get("has_more") or not data:
                return charges
            starting = data[-1]["id"]
        except (KeyError, TypeError, AttributeError, ValueError):
            raise FeeUnavailable("invalid stripe invoice response") from None
    raise FeeUnavailable("stripe invoice pagination did not terminate")


def subscription_fee(txn: dict, charges: dict | set[str] | None) -> bool:
    """Whether a balance transaction's fee is a subscription cost (ruling (g), 2026-11-28).

    Subscription = a charge/payment that paid an invoice (`charges`, from the invoice
    list; or, when expanded, a source charge carrying `invoice`), or a Stripe Billing
    fee (`stripe_fee` rows whose description names Billing). Everything else
    (non-invoice charges such as one-off payments, Radar/Tax/payout and other fees) is
    the non-software memo. Nothing unclassifiable is guessed as a subscription.
    """
    kind = txn.get("type")
    if kind in ("charge", "payment"):
        source = txn.get("source")
        if isinstance(source, dict):
            return bool(source.get("invoice")) or (charges is not None and source.get("id") in charges)
        return charges is not None and source in charges
    if kind == "stripe_fee":
        return "billing" in str(txn.get("description") or "").lower()
    return False


_ISO_DAY = r"(\d{4}-\d{2}-\d{2})"
# "(2026-11-01 - 2026-11-30)", "(2026-11-01 to 2026-11-30)": an inclusive date range.
_BILLING_RANGE = re.compile(r"\(\s*%s\s*(?:-|\u2013|\u2014|to)\s*%s\s*\)" % (_ISO_DAY, _ISO_DAY), re.IGNORECASE)
# "(2026-11)": a calendar month.
_BILLING_MONTH = re.compile(r"\(\s*(\d{4})-(\d{2})\s*\)")


def billing_cycle_days(description: str) -> int | None:
    """Days in the billing cycle a Stripe Billing fee's description names, or None.

    Accepts an inclusive date range "(YYYY-MM-DD - YYYY-MM-DD)" or a calendar month
    "(YYYY-MM)". Anything else (no period, a malformed or reversed date, a cycle longer
    than BILLING_FEE_MAX_PERIOD_DAYS) is None: the fee is never spread on a guess.
    """
    try:
        match = _BILLING_RANGE.search(description)
        if match:
            first, last = (dt.date.fromisoformat(part) for part in match.groups())
            days = (last - first).days + 1
        else:
            match = _BILLING_MONTH.search(description)
            if not match:
                return None
            year, month = int(match.group(1)), int(match.group(2))
            first = dt.date(year, month, 1)
            days = ((first.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - first).days
    except ValueError:
        return None
    return days if 1 <= days <= BILLING_FEE_MAX_PERIOD_DAYS else None


def billing_fee_period(txn: dict, day: str) -> tuple[str, int] | None:
    """The recognition period of a standalone Stripe Billing fee: from its posting day,
    over as many days as the cycle it bills.

    The fee posts after its cycle closes (November's on December 1). Spreading it back
    over the cycle itself would land every slice on days the daily ledger has already
    assembled, and the fee would drop out of it; so it is recognized over the next cycle
    of the same length instead, a one-cycle lag that keeps the monthly fee off a single
    day without restating past days. A fee whose description names no usable cycle
    stays on its posting day.
    """
    if txn.get("type") != "stripe_fee" or "billing" not in str(txn.get("description") or "").lower():
        return None
    days = billing_cycle_days(str(txn.get("description") or ""))
    return (day, days) if days and days > 1 else None


def charge_period(txn: dict, charges: dict | None) -> tuple[str, int] | None:
    """The billing period a subscription charge paid for, when the invoice list gave one."""
    if not isinstance(charges, dict) or txn.get("type") not in ("charge", "payment"):
        return None
    source = txn.get("source")
    source = source.get("id") if isinstance(source, dict) else source
    return charges.get(source)


def aggregate_fees(
    get, window: list[str], charges: dict | set[str] | None = None, split: bool = False, history_days: int = 0
) -> list[dict]:
    """Sum fee/amount/count per UTC created day over every balance-transaction type.

    Each row's `fee` is summed exactly as the API represents it (see
    `fee_minor`): positive when assessed, and a non-zero fee on any row type —
    an explicitly represented fee return — keeps its sign. No refund-specific
    sign is invented. Non-USD rows are counted, never summed (no implicit FX).
    A charge converted into the account's USD balance already arrives as a
    `usd` row with `exchange_rate` set (docs: the EUR charge example lands as a
    USD balance transaction), so the foreign count covers only balances held in
    other currencies, which carry no conversion data of their own.

    When `charges` maps each invoice charge to its billing period, every row also
    carries `subscription_fee_recognized_usd`: each subscription charge's fee
    spread evenly over the days of the period it paid for (an annual plan over
    its year, a monthly plan over its month), the basis MRR uses (David
    2026-12-04). A standalone Stripe Billing fee posted on or after
    BILLING_RECOGNITION_FROM whose description names its monthly cycle is spread
    over a cycle of that length from its posting day (`billing_fee_period`); earlier
    Billing fees, other Billing fees and charges without a period stay on their day.
    Charge rows posted before RECOGNITION_FROM always stay on their day.
    `history_days` reaches back before the window so periods that began earlier
    still land their slices in it; those earlier rows feed only the recognized
    figure, never the cash columns.
    """
    recognize = split and isinstance(charges, dict)
    first = dt.date.fromisoformat(window[0]) - dt.timedelta(days=history_days if recognize else 0)
    start = dt.datetime.combine(first, dt.time(), dt.timezone.utc)
    end_excl = dt.datetime.fromisoformat(window[-1] + "T00:00:00+00:00") + dt.timedelta(days=1)
    days = {
        day: {"fee": 0, "subscription_fee": 0, "recognized": 0.0, "volume": 0, "count": 0, "foreign": 0}
        for day in window
    }
    billing = collections.Counter()  # Billing fees spread vs kept on their day: counts only
    starting = None
    for _ in range(FEE_MAX_PAGES):
        params = {
            "limit": 100,
            "created[gte]": int(start.timestamp()),
            "created[lt]": int(end_excl.timestamp()),
        }
        if split and charges is None:
            params["expand[]"] = "data.source"
        if split:
            params["_stripe_version"] = FEE_STRIPE_VERSION
        if starting:
            params["starting_after"] = starting
        page = fee_page(get, params)
        try:
            data = page["data"]
            for txn in data:
                day = dt.datetime.fromtimestamp(int(txn["created"]), dt.timezone.utc).date().isoformat()
                bucket = days.get(day)
                if bucket is None and not (recognize and first.isoformat() <= day < window[0]):
                    raise FeeUnavailable("stripe fee day outside requested window")
                if (txn.get("currency") or "usd") != "usd":
                    if bucket is not None:
                        bucket["foreign"] += 1
                        bucket["count"] += 1
                    continue
                fee = fee_minor(txn) or standalone_fee_minor(txn)
                is_sub = split and subscription_fee(txn, charges)
                if recognize and is_sub:
                    period = None
                    if day >= RECOGNITION_FROM:
                        period = charge_period(txn, charges)
                    if period is None and day >= BILLING_RECOGNITION_FROM:
                        period = billing_fee_period(txn, day)
                    if txn.get("type") == "stripe_fee" and day >= BILLING_RECOGNITION_FROM:
                        billing["spread" if period else "on_day"] += 1
                    if period is None:
                        if bucket is not None:
                            bucket["recognized"] += fee
                    else:
                        period_start, span = period
                        slice_ = fee / span
                        first_day = dt.date.fromisoformat(period_start)
                        for offset in range(span):
                            target = days.get((first_day + dt.timedelta(days=offset)).isoformat())
                            if target is not None:
                                target["recognized"] += slice_
                if bucket is None:
                    continue  # history rows feed only the recognized figure
                bucket["fee"] += fee
                if is_sub:
                    bucket["subscription_fee"] += fee
                if txn.get("type") in ("charge", "payment"):
                    bucket["volume"] += int(txn.get("amount") or 0)
                bucket["count"] += 1
            if not page.get("has_more") or not data:
                break
            starting = data[-1]["id"]
        except FeeUnavailable:
            raise
        except (KeyError, TypeError, ValueError):
            raise FeeUnavailable("invalid stripe balance-transaction response") from None
    else:
        raise FeeUnavailable("stripe fee pagination did not terminate")
    if billing:
        sys.stderr.write(
            "Stripe Billing fees: %d spread over their cycle, %d on their posting day (no cycle in description)\n"
            % (billing["spread"], billing["on_day"])
        )
    return [
        {
            "date": day,
            "fee_usd": round(bucket["fee"] / 100, 6),
            **({"subscription_fee_usd": round(bucket["subscription_fee"] / 100, 6)} if split else {}),
            **({"subscription_fee_recognized_usd": round(bucket["recognized"] / 100, 6)} if recognize else {}),
            "volume_usd": round(bucket["volume"] / 100, 6),
            "transaction_count": bucket["count"],
            "foreign_transaction_count": bucket["foreign"],
        }
        for day, bucket in days.items()
    ]


def split_fees(get, window: list[str]) -> tuple[list[dict], str]:
    """Fees with the subscription split, by the narrowest permission that works.

    1) paid-invoice charge ids (Billing read), 2) expanded source charges (Charges
    read), 3) no split: the rows carry no `subscription_fee_usd` and the ledger
    shows both Stripe lines unavailable rather than a guess. A missing balance
    scope still raises PermissionError from the final unsplit read.
    """
    try:
        charges = invoice_charges(get, window, RECOGNITION_HISTORY_DAYS)
        rows = aggregate_fees(get, window, charges, split=True, history_days=RECOGNITION_HISTORY_DAYS)
        return rows, "invoice_charges"
    except PermissionError:
        sys.stderr.write("WARNING: Stripe invoice read unavailable; trying expanded charges\n")
    try:
        return aggregate_fees(get, window, None, split=True), "expanded_source"
    except PermissionError:
        sys.stderr.write("WARNING: Stripe charge expansion unavailable; fee split unavailable\n")
    return aggregate_fees(get, window), "unavailable"


def trial_windows(subscriptions) -> dict:
    """Hashed per-user Stripe trial windows, for the unit-cost `trial` flag.

    Uses the subscription list this pull already reads (no extra API call). Same subscription
    filter as `compute_trial_conversion_daily`: Omi plans only (no marketplace `app_id`), never
    `incomplete`/`incomplete_expired`, and only subscriptions with a real trial interval. The
    owning uid is `metadata.uid`, which checkout and the subscription webhooks write; a trial
    without it cannot be joined to a user-day and is only counted in `unmapped_trial_subs`.
    The uid is stripped of surrounding whitespace and hashed in flight, so a padded
    `metadata.uid` joins the canonical user-day key; no subscription, customer id or raw uid is written.
    """
    rows, unmapped = [], 0
    for s in subscriptions:
        meta = s.get("metadata") or {}
        if meta.get("app_id") or s.get("status") in ("incomplete", "incomplete_expired"):
            continue
        ts, te = s.get("trial_start"), s.get("trial_end")
        if ts is None or te is None or te <= ts:
            continue
        uid = meta.get("uid")
        if not isinstance(uid, str) or not uid.strip():
            unmapped += 1
            continue
        ended = s.get("ended_at")
        rows.append(
            {
                "uid_hash": uid_hash(uid),
                "trial_start": int(ts),
                "trial_end": int(te),
                "ended_at": int(ended) if ended is not None else None,
            }
        )
    rows.sort(key=lambda r: (r["uid_hash"], r["trial_start"]))
    return {"status": "ready", "rows": rows, "unmapped_trial_subs": unmapped}


def counted(sub: dict) -> bool:
    return sub["status"] in COUNTED_STATUSES and not (sub.get("metadata") or {}).get("app_id")


def summarize_book(subscriptions, price_plan: dict) -> dict:
    """Aggregate counted subscriptions into the plan book. Aggregates only: customer
    ids are used to count distinct payers and are never written.

    A customer counts once per plan (`paying_subs`) and once overall
    (`paying_customers`), however many subscription items they hold. `mrr_usd`
    sums USD prices only; a non-USD price keeps its payer in the counts, adds its
    native monthly amount to `non_usd_mrr_native[currency]`, and is tallied in
    `non_usd_paying_subs` so the wall can label the USD figure partial. ARPU is
    USD MRR over USD payers.
    """
    by_plan = collections.defaultdict(
        lambda: {"paying": set(), "trialing": set(), "non_usd": set(), "mrr_usd": 0.0, "cancel_at_period_end": 0}
    )
    by_price = collections.defaultdict(lambda: {"subs": 0, "trialing": 0, "mrr": 0.0})
    paying_customers, non_usd_paying = set(), set()
    non_usd_mrr = collections.defaultdict(float)
    scanned = 0
    for s in subscriptions:
        if not counted(s):
            continue
        scanned += 1
        customer = str(s.get("customer") or s["id"])
        trialing = s["status"] == "trialing"
        plans_seen = set()
        for it in s["items"]["data"]:
            p = it["price"]
            plan = price_plan.get(p["id"], "unmapped:" + p["id"])
            currency = (p.get("currency") or "usd").lower()
            m = apply_coupon(monthly_amount(p, it.get("quantity") or 1), s, p)
            g = by_plan[plan]
            if trialing:
                g["trialing"].add(customer)
            else:
                g["paying"].add(customer)
                paying_customers.add(customer)
                if currency == "usd":
                    g["mrr_usd"] += m
                else:
                    g["non_usd"].add(customer)
                    non_usd_paying.add(customer)
                    non_usd_mrr[currency] += m
            if plan not in plans_seen:
                plans_seen.add(plan)
                g["cancel_at_period_end"] += bool(s.get("cancel_at_period_end"))
            q = by_price[(plan, p["id"], (p.get("recurring") or {}).get("interval"), p.get("unit_amount"), currency)]
            q["subs"] += 1
            q["trialing"] += trialing
            q["mrr"] += 0.0 if trialing or currency != "usd" else m
    rows = []
    for plan, g in by_plan.items():
        usd_payers = len(g["paying"] - g["non_usd"])
        rows.append(
            {
                "plan": plan,
                "paying_subs": len(g["paying"]),
                "trialing_subs": len(g["trialing"]),
                "mrr_usd": round(g["mrr_usd"], 2),
                "arpu_usd": round(g["mrr_usd"] / usd_payers, 4) if usd_payers else 0.0,
                "cancel_at_period_end": g["cancel_at_period_end"],
                # Book-wide distinct counts, repeated on every plan row so the loader
                # can carry them without a second table (the wall takes MAX per day).
                "paying_customers": len(paying_customers),
                "non_usd_paying_subs": len(non_usd_paying),
            }
        )
    rows.sort(key=lambda x: -x["mrr_usd"])
    return {
        "subscriptions_scanned": scanned,
        "paying_customers": len(paying_customers),
        "non_usd_paying_subs": len(non_usd_paying),
        "non_usd_mrr_native": {k: round(v, 2) for k, v in sorted(non_usd_mrr.items())},
        "by_plan": rows,
        "by_price": [
            {"plan": k[0], "price_id": k[1], "interval": k[2], "unit_amount": k[3], "currency": k[4], **v}
            for k, v in sorted(by_price.items(), key=lambda kv: -kv[1]["mrr"])
        ],
    }


def subscription_interval(sub: dict) -> str:
    items = sub.get("items") or {}
    data = items.get("data") or []
    intervals = {((it.get("price") or {}).get("recurring") or {}).get("interval") for it in data}
    for interval in ("month", "year"):
        if not items.get("has_more") and intervals == {interval}:
            return interval
    return "other"


def subscription_usd_monthly(sub: dict) -> float:
    total = 0.0
    for it in (sub.get("items") or {}).get("data") or []:
        price = it.get("price") or {}
        if (price.get("currency") or "usd").lower() != "usd":
            continue
        total += apply_coupon(monthly_amount(price, it.get("quantity") or 1), sub, price)
    return total


def _ts(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _discount_dicts(sub: dict) -> list[dict]:
    """Expanded discounts (``discount`` and ``discounts``); a bare id names no coupon."""
    return [d for d in [sub.get("discount"), *(sub.get("discounts") or [])] if isinstance(d, dict)]


def _coupon_of(discount: dict) -> dict:
    coupon = discount.get("coupon") or (discount.get("source") or {}).get("coupon")
    return coupon if isinstance(coupon, dict) else {"id": coupon}


def subscription_class(sub: dict) -> str:
    """`prepaid_term`, `shopify_year`, `full_coupon` or `organic` (profit basis 2026-12-18.1)."""
    meta = sub.get("metadata") or {}
    if meta.get(PREPAID_CODE_MARKER) == "1" or any(str(meta.get(k) or "").strip() for k in PREPAID_MARKERS):
        return "prepaid_term"
    discounts = _discount_dicts(sub)
    if any(_coupon_of(d).get("id") in SHOPIFY_YEAR_COUPONS for d in discounts):
        return "shopify_year"
    items = (sub.get("items") or {}).get("data") or []
    for d in discounts:
        coupon = _coupon_of(d)
        if (coupon.get("percent_off") or 0) >= 100:
            return "full_coupon"
        if coupon.get("amount_off"):
            currency = (coupon.get("currency") or "usd").lower()
            owed = sum(
                (it.get("price") or {}).get("unit_amount") or 0
                for it in items
                if ((it.get("price") or {}).get("currency") or "usd").lower() == currency
            )
            if owed and coupon["amount_off"] >= owed:
                return "full_coupon"
    return "organic"


def prepaid_term(sub: dict, book_paying: bool = False) -> dict | None:
    """The prepaid term recognized as revenue at a retention-weighted price over its days, or None.

    A `prepaid_days` trial is the term (its last `prepaid_days` days); another marked trial is its
    trial window; a marked term with no trial (a prepaid code: 100%-off discount and `cancel_at`)
    runs from its start for `prepaid_days`, else to `cancel_at`; a Shopify year code is its
    discount's start..end. `book_paying`: the same snapshot's book counts it as paying, so its trial
    window is never also recognized (the trial credit's point-in-time rule). Stops at `ended_at` or an
    earlier `cancel_at`, never `canceled_at` (set at creation on scheduled no-card grants). USD only.
    """
    if (sub.get("metadata") or {}).get("app_id") or sub.get("status") in ("incomplete", "incomplete_expired"):
        return None
    kind = subscription_class(sub)
    if kind not in ("prepaid_term", "shopify_year"):
        return None
    ts, te = _ts(sub.get("trial_start")), _ts(sub.get("trial_end"))
    trial = (ts, te) if ts and te and te > ts else None
    if kind == "prepaid_term":
        try:
            days = max(0, int(str((sub.get("metadata") or {}).get("prepaid_days") or "").strip()))
        except ValueError:
            days = 0
        if trial:
            start, end = trial
            if days:
                start = max(start, end - days * 86400)
        else:
            start = _ts(sub.get("start_date")) or _ts(sub.get("created"))
            end = (start + days * 86400) if start and days else _ts(sub.get("cancel_at"))
            if not start or not end:
                return None
    else:
        windows = [
            (_ts(d.get("start")), _ts(d.get("end")))
            for d in _discount_dicts(sub)
            if _coupon_of(d).get("id") in SHOPIFY_YEAR_COUPONS
        ]
        windows = [(a, b) for a, b in windows if a and b and b > a]
        if not windows:
            return None
        start, end = max(windows, key=lambda w: w[1])
    for stop in (_ts(sub.get("ended_at")), _ts(sub.get("cancel_at"))):
        if stop and stop < end:
            end = stop
    usd_list = sum(
        monthly_amount(it["price"], it.get("quantity") or 1)
        for it in (sub.get("items") or {}).get("data") or []
        if ((it.get("price") or {}).get("currency") or "usd").lower() == "usd"
    )
    if end <= start or usd_list <= 0:
        return None
    return {
        "customer": str(sub.get("customer") or sub.get("id")),
        "start": start,
        "end": end,
        "usd_day": usd_list * PREPAID_PRICE_FACTOR / TRIAL_DAYS_PER_MONTH,
        "trial": None if book_paying else trial,
        # The cash book carries it at $0 outside a trial only when its coupon makes it $0 there.
        "book_zero": subscription_usd_monthly(sub) <= 0,
    }


def prepaid_revenue_day(terms: list[dict], day_end: int) -> float:
    """Prepaid-term revenue $/day at `day_end`: inside the term and carried at $0 by the cash book
    (trialing, or its 100%-off coupon); one customer once (the largest term)."""
    by_customer: dict[str, float] = {}
    for t in terms:
        if not t["start"] <= day_end < t["end"]:
            continue
        trial = t["trial"]
        if not ((trial and trial[0] <= day_end < trial[1]) or t["book_zero"]):
            continue
        by_customer[t["customer"]] = max(by_customer.get(t["customer"], 0.0), t["usd_day"])
    return sum(by_customer.values())


def compute_trial_conversion_daily(
    subscriptions: list[dict],
    paid_invoices: list[dict],
    start: str,
    end: str,
    exclude_paying_book: bool = True,
    pulled_at: int | None = None,
) -> list[dict]:
    """Reconstruct daily <=31d standard trial counts, rolling 60d cohort conversion rates,
    and daily expected MRR credit (Option A, David 2026-12-06).

    Clamps `start` to TRIAL_SERIES_START (2026-11-08, first live daily plan_revenue_daily
    snapshot); dates before that stay absent/NULL rather than mixing a backfilled book.
    Only aggregate counts and dollar totals are emitted (no customer or subscription IDs).

    Eligibility closes at UTC day end. Later cancellations are already
    represented in the conversion cohort.
    """
    start_day = max(dt.date.fromisoformat(start), dt.date.fromisoformat(TRIAL_SERIES_START))
    end_day = dt.date.fromisoformat(end)
    if start_day > end_day:
        return []

    max_std_sec = TRIAL_STANDARD_MAX_DAYS * 86400
    cohort_lookback_sec = TRIAL_COHORT_LOOKBACK_DAYS * 86400
    follow_up_sec = TRIAL_FOLLOW_UP_DAYS * 86400
    creation_lookback_sec = TRIAL_CREATION_LOOKBACK_DAYS * 86400

    # Index positive paid invoice payment timestamps by subscription ID.
    paid_by_sub: dict[str, list[int]] = collections.defaultdict(list)
    for inv in paid_invoices:
        if inv.get("status") != "paid" or (inv.get("amount_paid") or 0) <= 0:
            continue
        details = (inv.get("parent") or {}).get("subscription_details") or {}
        sub_id = inv.get("subscription") or details.get("subscription")
        if not sub_id:
            continue
        paid_at = (inv.get("status_transitions") or {}).get("paid_at")
        if paid_at is None:
            paid_at = inv.get("created")
        if paid_at is not None:
            paid_by_sub[str(sub_id)].append(int(paid_at))

    # Pre-extract Omi-plan subscriptions with trial bounds (exclude marketplace app_id and incomplete).
    parsed = []
    for s in subscriptions:
        if (s.get("metadata") or {}).get("app_id"):
            continue
        if s.get("status") in ("incomplete", "incomplete_expired"):
            continue
        ts, te = s.get("trial_start"), s.get("trial_end")
        if ts is None or te is None or te <= ts:
            continue
        created = s.get("created")
        if created is None:
            continue
        parsed.append(
            (
                str(s["id"]),
                int(created),
                int(ts),
                int(te),
                int(s["canceled_at"]) if s.get("canceled_at") is not None else None,
                int(s["ended_at"]) if s.get("ended_at") is not None else None,
                subscription_interval(s),
                subscription_usd_monthly(s),
                exclude_paying_book and counted(s) and s["status"] != "trialing",
                subscription_class(s) == "organic",
            )
        )
    terms = [
        t
        for t in (
            prepaid_term(s, exclude_paying_book and counted(s) and s.get("status") != "trialing") for s in subscriptions
        )
        if t
    ]

    rows = []
    day = start_day
    while day <= end_day:
        day_end = int(dt.datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=dt.timezone.utc).timestamp())
        cohort_lo = day_end - cohort_lookback_sec
        cohort_hi = day_end - follow_up_sec
        creation_lo = day_end - creation_lookback_sec

        std_counts = {"month": 0, "year": 0, "other": 0}
        std_mrr = {"month": 0.0, "year": 0.0, "other": 0.0}
        long_trialing = 0
        cohort_counts = {"month": 0, "year": 0, "other": 0}
        conv_counts = {"month": 0, "year": 0, "other": 0}
        # Profit basis 2026-12-18.1: the organic subset (no prepaid, Shopify-coupon or 100%-off).
        org_counts = {"month": 0, "year": 0, "other": 0}
        org_mrr = {"month": 0.0, "year": 0.0, "other": 0.0}
        org_cohort = {"month": 0, "year": 0, "other": 0}
        org_conv = {"month": 0, "year": 0, "other": 0}

        for sub_id, created, ts, te, canceled_at, ended_at, interval, usd_mrr, in_book_mrr, organic in parsed:
            is_standard = (te - ts) <= max_std_sec

            # 1. Active trial at end of UTC day D (not yet canceled/ended), and not already
            # paying in the book whose MRR is written against day D.
            # A later conversion cannot be in day D's cash snapshot.
            paired_book = in_book_mrr and (pulled_at is None or pulled_at <= day_end)
            if ts <= day_end < te and not paired_book:
                if (canceled_at is None or canceled_at > day_end) and (ended_at is None or ended_at > day_end):
                    if is_standard:
                        std_counts[interval] += 1
                        std_mrr[interval] += usd_mrr
                        if organic:
                            org_counts[interval] += 1
                            org_mrr[interval] += usd_mrr
                    else:
                        long_trialing += 1

            # 2. Rolling 60-day standard-trial conversion cohort ending 7-60d before day_end.
            if is_standard and creation_lo <= created <= day_end and cohort_lo <= te <= cohort_hi:
                cohort_counts[interval] += 1
                paid_times = paid_by_sub.get(sub_id)
                converted = bool(paid_times) and any(
                    te < pt <= te + follow_up_sec and pt <= day_end for pt in paid_times
                )
                conv_counts[interval] += converted
                if organic:
                    org_cohort[interval] += 1
                    org_conv[interval] += converted

        cohort_total = sum(cohort_counts.values())
        cohort_conv = sum(conv_counts.values())
        if cohort_total > 0:
            blended_cohort = cohort_conv / cohort_total
            rate_month = (conv_counts["month"] / cohort_counts["month"]) if cohort_counts["month"] else blended_cohort
            rate_year = (conv_counts["year"] / cohort_counts["year"]) if cohort_counts["year"] else blended_cohort
            std_total = sum(std_counts.values())
            total_trialing = std_total + long_trialing
            credited_share = (std_total / total_trialing) if total_trialing else 0.0
            mix_month = (std_counts["month"] / std_total) if std_total else 0.0
            mix_year = (std_counts["year"] / std_total) if std_total else 0.0
            blended_rate = (mix_month * rate_month + mix_year * rate_year) if std_total else blended_cohort
            expected_mrr_usd = (
                std_mrr["month"] * rate_month + std_mrr["year"] * rate_year + std_mrr["other"] * blended_cohort
            )
            credit_day = expected_mrr_usd / TRIAL_DAYS_PER_MONTH
            org_total = sum(org_cohort.values())
            org_blended = (sum(org_conv.values()) / org_total) if org_total else None
            org_rate_month = (org_conv["month"] / org_cohort["month"]) if org_cohort["month"] else None
            org_rate_year = (org_conv["year"] / org_cohort["year"]) if org_cohort["year"] else None
            if org_blended is not None:
                org_month = org_rate_month if org_rate_month is not None else org_blended
                org_year = org_rate_year if org_rate_year is not None else org_blended
                org_std = sum(org_counts.values())
                org_rate = (
                    ((org_counts["month"] * org_month + org_counts["year"] * org_year) / org_std)
                    if org_std
                    else org_blended
                )
                org_credit = (
                    org_mrr["month"] * org_month + org_mrr["year"] * org_year + org_mrr["other"] * org_blended
                ) / TRIAL_DAYS_PER_MONTH
            rows.append(
                {
                    "date": day.isoformat(),
                    "standard_trialing_subs": std_total,
                    "long_trialing_subs": long_trialing,
                    "total_trialing_subs": total_trialing,
                    "credited_trial_share": round(credited_share, 6),
                    "conversion_rate_month": round(rate_month, 6),
                    "conversion_rate_year": round(rate_year, 6),
                    "trialing_mix_month": round(mix_month, 6),
                    "trialing_mix_year": round(mix_year, 6),
                    "trial_conversion_rate": round(blended_rate, 6),
                    "trial_credit_usd_day": round(credit_day, 4),
                    "cohort_trials": cohort_total,
                    "cohort_converted": cohort_conv,
                    # Profit basis 2026-12-18.1. The delta is organic credit minus this run's credit,
                    # so the view adds only the cohort change to the published credit.
                    "prepaid_revenue_usd_day": round(prepaid_revenue_day(terms, day_end), 4),
                    "trial_credit_organic_delta_usd_day": (
                        round(org_credit - credit_day, 4) if org_blended is not None else None
                    ),
                    "trial_conversion_rate_organic": round(org_rate, 6) if org_blended is not None else None,
                    "conversion_rate_month_organic": (round(org_rate_month, 6) if org_rate_month is not None else None),
                    "conversion_rate_year_organic": (round(org_rate_year, 6) if org_rate_year is not None else None),
                }
            )
        day += dt.timedelta(days=1)
    return rows


def _record_trial_fallback(reason: str) -> None:
    """Emit shared fallback telemetry when trial conversion reconstruction is skipped."""
    try:
        from utils.observability.fallback import record_fallback
    except ImportError:
        # The FinOps job image ships only scripts/finops, so the shared emitter is absent
        # there; never drop the degraded outcome silently.
        sys.stderr.write("WARNING finops fallback stripe_trial_conversion -> skipped reason=%s\n" % reason)
        return
    record_fallback(
        component="other",
        from_mode="stripe_trial_conversion",
        to_mode="skipped",
        reason=reason,
        outcome="degraded",
    )


def pull_trial_conversion(
    get, raw: pathlib.Path, subscriptions: list[dict], start: str, end: str, exclude_paying_book: bool = True
) -> None:
    """Pull paid invoices once and emit aggregate daily trial conversion + credit rows."""
    path = raw / TRIAL_FILE
    path.unlink(missing_ok=True)
    start_day = max(dt.date.fromisoformat(start), dt.date.fromisoformat(TRIAL_SERIES_START))
    end_day = dt.date.fromisoformat(end)
    if start_day > end_day:
        path.write_text(
            json.dumps({"status": "ready", "start": start_day.isoformat(), "end": end_day.isoformat(), "rows": []})
        )
        return
    # Paid invoices can be created slightly before trial_end; reach back across the full
    # earliest cohort creation bound so no qualifying conversion invoice is missed.
    earliest_created = (
        int(dt.datetime(start_day.year, start_day.month, start_day.day, tzinfo=dt.timezone.utc).timestamp())
        - TRIAL_CREATION_LOOKBACK_DAYS * 86400
    )
    end_ts = int(dt.datetime(end_day.year, end_day.month, end_day.day, 23, 59, 59, tzinfo=dt.timezone.utc).timestamp())
    paid_invoices: list[dict] = []
    starting: str | None = None
    try:
        for _ in range(FEE_MAX_PAGES):
            params: dict = {
                "status": "paid",
                "limit": 100,
                "created[gte]": earliest_created,
                "created[lte]": end_ts,
            }
            if starting:
                params["starting_after"] = starting
            page = get("/invoices", **params)
            data = page.get("data") or []
            paid_invoices.extend(data)
            if not page.get("has_more"):
                break
            if not data or data[-1]["id"] == starting:
                raise FeeUnavailable("stripe trial invoices pagination did not advance")
            starting = data[-1]["id"]
        else:
            raise FeeUnavailable("stripe trial invoices exceeded %d-page budget" % FEE_MAX_PAGES)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            sys.stderr.write("WARNING: Stripe trial conversion skipped: invoice read permission unavailable\n")
            _record_trial_fallback("permission_unavailable")
            path.write_text(json.dumps({"status": "skipped", "reason": "permission_unavailable"}))
            return
        sys.stderr.write("WARNING: Stripe trial conversion skipped: HTTP %d\n" % error.code)
        _record_trial_fallback("http_error")
        path.write_text(json.dumps({"status": "skipped", "reason": "error"}))
        return
    except (FeeUnavailable, OSError, ValueError, SystemExit) as error:
        sys.stderr.write("WARNING: Stripe trial conversion skipped: %s\n" % error)
        _record_trial_fallback("error")
        path.write_text(json.dumps({"status": "skipped", "reason": "error"}))
        return

    rows = compute_trial_conversion_daily(
        subscriptions,
        paid_invoices,
        start_day.isoformat(),
        end_day.isoformat(),
        exclude_paying_book,
        int(dt.datetime.now(dt.timezone.utc).timestamp()) if exclude_paying_book else None,
    )
    path.write_text(
        json.dumps(
            {
                "status": "ready",
                "start": start_day.isoformat(),
                "end": end_day.isoformat(),
                "invoices_scanned": len(paid_invoices),
                "rows": rows,
            },
            indent=1,
        )
    )
    if rows:
        last = rows[-1]
        sys.stderr.write(
            "Stripe trial conversion %s..%s (%d days, %d paid invoices): latest std=%d long=%d blended_conv=%.1f%% credit=$%.2f/d\n"
            % (
                rows[0]["date"],
                last["date"],
                len(rows),
                len(paid_invoices),
                last["standard_trialing_subs"],
                last["long_trialing_subs"],
                last["trial_conversion_rate"] * 100.0,
                last["trial_credit_usd_day"],
            )
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument(
        "--end",
        default=dt.datetime.now(dt.timezone.utc).date().isoformat(),
        help="last fee UTC day, inclusive; the fee window refreshes 90 days ending here",
    )
    ap.add_argument(
        "--trial-start",
        default=None,
        help="first UTC day for trial_conversion_daily reconstruction (clamped to %s; default --end)"
        % TRIAL_SERIES_START,
    )
    ap.add_argument(
        "--no-exclude-paying-book",
        dest="exclude_paying_book",
        action="store_false",
        help="credit trials the live book already counts as paying; for --spend-only backfills, which"
        " never rewrite plan_revenue_daily.mrr_usd",
    )
    a = ap.parse_args()
    hdr = auth_header()

    def get(path: str, **params):
        headers = {"Authorization": hdr}
        version = params.pop("_stripe_version", None)
        if version:
            headers["Stripe-Version"] = version
        q = urllib.parse.urlencode(params, doseq=True)
        req = urllib.request.Request("https://api.stripe.com/v1" + path + "?" + q, headers=headers)
        try:
            with auth_http.open_authenticated(req, timeout=60) as response:
                return json.load(response)
        except auth_http.RedirectRefused:
            raise SystemExit("stripe redirect refused") from None

    price_plan = {}
    if CATALOG.exists():
        cat = json.load(open(CATALOG))
        price_plan = {
            x["price_id"]: x["plan_id"]
            for x in cat.get("recognized_stripe_prices", [])
            if x.get("environment") == "prod"
        }

    def subscriptions():
        starting = None
        while True:
            params = dict(limit=100, status="all")
            if starting:
                params["starting_after"] = starting
            r = get("/subscriptions", **params)
            yield from r["data"]
            if not r.get("has_more"):
                break
            starting = r["data"][-1]["id"]

    captured = dt.datetime.now(dt.timezone.utc)
    subs = list(subscriptions())
    if dt.datetime.now(dt.timezone.utc).date() != captured.date():
        raise SystemExit("Stripe book crossed UTC midnight; retry")
    book = summarize_book(subs, price_plan)
    book["snapshot_date"] = captured.date().isoformat()
    raw = pathlib.Path(a.raw)
    raw.mkdir(parents=True, exist_ok=True)
    (raw / "stripe_plan_mrr.json").write_text(json.dumps(book, indent=1))
    windows = trial_windows(subs)
    (raw / TRIAL_WINDOWS_FILE).write_text(json.dumps(windows))
    sys.stderr.write(
        "trial windows: %d mapped, %d without metadata.uid\n" % (len(windows["rows"]), windows["unmapped_trial_subs"])
    )
    for x in book["by_plan"]:
        sys.stderr.write(
            "  %-24s paying=%-5d trial=%-4d mrr=$%-10.2f arpu=$%.2f\n"
            % (x["plan"], x["paying_subs"], x["trialing_subs"], x["mrr_usd"], x["arpu_usd"])
        )
    sys.stderr.write(
        "subscriptions scanned: %d | paying customers: %d | non-USD payers: %d %s\n"
        % (
            book["subscriptions_scanned"],
            book["paying_customers"],
            book["non_usd_paying_subs"],
            json.dumps(book["non_usd_mrr_native"]) if book["non_usd_mrr_native"] else "",
        )
    )
    # After the book: fee or trial-conversion skips must never lose the subscription snapshot.
    pull_fees(get, raw, a.end)
    pull_trial_conversion(get, raw, subs, a.trial_start or a.end, a.end, a.exclude_paying_book)


if __name__ == "__main__":
    main()
