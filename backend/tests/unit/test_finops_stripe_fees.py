"""Hermetic Stripe fee-contract tests. Synthetic API shapes only: no account
reads, identifiers, network or credentials. The book (stripe_plan_mrr.json) and
the fee artifact (stripe_fee_daily.json) are separate so a fee-leg skip can
never lose the subscription snapshot.
"""

import datetime as dt
import importlib.util
import json
import pathlib
import urllib.error

import pytest

FINOPS = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "finops"


def load(name):
    spec = importlib.util.spec_from_file_location("test_" + name, FINOPS / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def stripe(monkeypatch):
    monkeypatch.syspath_prepend(str(FINOPS))
    monkeypatch.delenv("FINOPS_AUTH", raising=False)
    return load("pull_stripe")


def txn(created_epoch, fee, amount, type_="charge", currency="usd", fee_details="default"):
    return {
        "id": "txn_%d_%d" % (created_epoch, fee),
        "object": "balance_transaction",
        "created": created_epoch,
        "amount": amount,
        "fee": fee,
        # When present, fee_details is the authoritative breakdown and must sum
        # to `fee` (the producer cross-checks; see test below). By default the
        # fixture mirrors the API's own consistency.
        "fee_details": (
            (
                [
                    {
                        "amount": fee,
                        "application": None,
                        "currency": currency,
                        "description": "Stripe processing fees",
                        "type": "stripe_fee",
                    }
                ]
                if fee
                else []
            )
            if fee_details == "default"
            else fee_details
        ),
        "net": amount - fee,
        "currency": currency,
        "type": type_,
    }


def epoch(day):
    return int(dt.datetime.fromisoformat(day + "T12:00:00+00:00").timestamp())


def test_fees_sum_per_utc_day_refund_documented_shape_and_foreign_counted(stripe):
    # Refund representation follows the documented contract
    # (docs.stripe.com/api/balance_transactions/object): `fee` is "Represented
    # as a positive integer when assessed" and the funds direction lives in
    # `amount` ("A positive value represents funds charged to another party,
    # and a negative value represents funds sent to another party"). The API's
    # own documented example of a funds-out transaction carries fee 0 with
    # empty fee_details, so a refund is booked at its represented fee — 0 —
    # and never assumed to carry a negative fee (Luna r2 P2).
    page = {
        "object": "list",
        "has_more": False,
        "data": [
            txn(epoch("2026-10-01"), 441, 19900),  # charge fee $4.41
            txn(epoch("2026-10-01"), 320, 12000, type_="payment"),
            # documented funds-out shape: negative amount, fee 0, no breakdown
            # (the doc's example transaction: amount -400, fee 0, fee_details [])
            txn(epoch("2026-10-01"), 0, -9500, type_="refund", fee_details=[]),
            txn(epoch("2026-10-02"), 105, 5000, type_="payout"),
            txn(epoch("2026-10-02"), 99, 4800, currency="eur"),  # counted, never summed
        ],
    }
    rows = stripe.aggregate_fees(lambda path, **params: page, ["2026-10-01", "2026-10-02"])
    by_day = {row["date"]: row for row in rows}
    assert by_day["2026-10-01"]["fee_usd"] == 7.61  # 4.41 + 3.20 + the refund's represented fee 0
    assert by_day["2026-10-01"]["volume_usd"] == 319.0  # charge + payment gross; refunds are not volume
    assert by_day["2026-10-01"]["transaction_count"] == 3
    assert by_day["2026-10-02"]["fee_usd"] == 1.05  # EUR row excluded from sums
    assert by_day["2026-10-02"]["volume_usd"] == 0
    assert by_day["2026-10-02"]["foreign_transaction_count"] == 1
    assert "txn_" not in json.dumps(rows)  # no identifiers persist


def test_refund_fee_taken_with_its_sign_only_when_represented(stripe):
    # No refund-specific sign is invented: a non-zero fee on a refund row is
    # counted only because Stripe explicitly represents it, and it keeps the
    # sign the API gives — a returned fee arrives as whatever Stripe sends,
    # and a fee assessed on the refund arrives positive ("positive when
    # assessed", docs.stripe.com/api/balance_transactions/object).
    returned = txn(epoch("2026-10-01"), -205, -9500, type_="refund")
    assessed = txn(epoch("2026-10-02"), 150, -4000, type_="refund")
    rows = stripe.aggregate_fees(
        lambda path, **params: {"object": "list", "has_more": False, "data": [returned, assessed]},
        ["2026-10-01", "2026-10-02"],
    )
    by_day = {row["date"]: row for row in rows}
    assert by_day["2026-10-01"]["fee_usd"] == -2.05  # explicitly represented return: sign kept
    assert by_day["2026-10-02"]["fee_usd"] == 1.50  # fee assessed on a refund: positive kept
    assert by_day["2026-10-01"]["volume_usd"] == 0 and by_day["2026-10-02"]["volume_usd"] == 0


def test_fee_details_breakdown_disagreement_is_a_shape_error(stripe):
    # fee_details is the authority when present: a row whose breakdown does not
    # sum to `fee` is rejected, never summed on a guess.
    mismatch = txn(
        epoch("2026-10-01"),
        441,
        19900,
        fee_details=[
            {
                "amount": 300,
                "application": None,
                "currency": "usd",
                "description": "Stripe processing fees",
                "type": "stripe_fee",
            }
        ],
    )
    with pytest.raises(stripe.FeeUnavailable, match="fee_details"):
        stripe.aggregate_fees(
            lambda path, **params: {"object": "list", "has_more": False, "data": [mismatch]},
            ["2026-10-01"],
        )


def test_fees_paginate_with_created_window_and_exclusive_end(stripe):
    pages = [
        {
            "object": "list",
            "has_more": True,
            "data": [txn(epoch("2026-10-01"), 100, 4000), txn(epoch("2026-10-02"), 50, 2000)],
        },
        {"object": "list", "has_more": False, "data": [txn(epoch("2026-10-02"), 25, 1000)]},
    ]
    calls = []

    def get(path, **params):
        assert path == "/balance_transactions"
        calls.append(params)
        return pages.pop(0)

    rows = stripe.aggregate_fees(get, ["2026-10-01", "2026-10-02"])
    assert calls[0]["created[gte]"] == int(dt.datetime.fromisoformat("2026-10-01T00:00:00+00:00").timestamp())
    assert calls[0]["created[lt]"] == int(dt.datetime.fromisoformat("2026-10-03T00:00:00+00:00").timestamp())
    assert calls[1]["starting_after"] == "txn_%d_%d" % (epoch("2026-10-02"), 50)
    assert {row["date"]: row["fee_usd"] for row in rows} == {"2026-10-01": 1.0, "2026-10-02": 0.75}


def test_fee_scope_denial_skips_with_reason_and_never_guesses(stripe, tmp_path, capsys):
    def get(path, **params):
        raise urllib.error.HTTPError("PRIVATE_URL", 403, "PRIVATE_BODY", {}, None)

    stripe.pull_fees(get, tmp_path, "2026-10-17")
    artifact = json.loads((tmp_path / "stripe_fee_daily.json").read_text())
    assert artifact == {"status": "skipped", "reason": "permission_unavailable"}
    err = capsys.readouterr().err
    assert "balance transactions" in err and "PRIVATE" not in err
    # A prior ready artifact cannot be reused after a skipped refresh.
    (tmp_path / "stripe_fee_daily.json").write_text('{"status":"ready","rows":["old"]}')
    stripe.pull_fees(get, tmp_path, "2026-10-17")
    assert json.loads((tmp_path / "stripe_fee_daily.json").read_text())["status"] == "skipped"


def test_fee_transport_failure_skips_without_failing_the_pull(stripe, tmp_path, capsys):
    def get(path, **params):
        raise urllib.error.HTTPError("PRIVATE_URL", 500, "PRIVATE_BODY", {}, None)

    stripe.pull_fees(get, tmp_path, "2026-10-17")
    artifact = json.loads((tmp_path / "stripe_fee_daily.json").read_text())
    assert artifact == {"status": "skipped", "reason": "error"}
    assert "PRIVATE" not in capsys.readouterr().err


def test_fee_ready_artifact_covers_every_window_day_including_zero(stripe, tmp_path):
    def get(path, **params):
        return {"object": "list", "has_more": False, "data": [txn(epoch("2026-10-17"), 88, 4000)]}

    stripe.pull_fees(get, tmp_path, "2026-10-17")
    artifact = json.loads((tmp_path / "stripe_fee_daily.json").read_text())
    assert artifact["status"] == "ready"
    assert artifact["start"] == (dt.date(2026, 10, 17) - dt.timedelta(days=89)).isoformat()
    assert len(artifact["rows"]) == 90
    assert artifact["rows"][-1] == {
        "date": "2026-10-17",
        "fee_usd": 0.88,
        "subscription_fee_usd": 0.0,  # the charge paid no invoice
        "subscription_fee_recognized_usd": 0.0,
        "volume_usd": 40.0,
        "transaction_count": 1,
        "foreign_transaction_count": 0,
    }
    assert all(row["fee_usd"] == 0 for row in artifact["rows"][:-1])  # fetched-but-zero days stay explicit
    assert artifact["split"] == "invoice_charges"


def test_subscription_fees_are_invoice_charges_plus_billing_fees(stripe):
    day = epoch("2026-10-01")
    sub = dict(txn(day, 300, 10000), source="ch_sub")
    one_off = dict(txn(day + 1, 200, 8000), source="ch_hw")
    billing = dict(txn(day + 2, 70, -70, type_="stripe_fee"), description="Billing - Usage Fee (2026-09)")
    radar = dict(txn(day + 3, 5, -5, type_="stripe_fee"), description="Radar (2026-09)")
    calls = []

    def get(path, **params):
        calls.append((path, params))
        if path == "/invoices":
            assert params["status"] == "paid" and params["_stripe_version"] == stripe.FEE_STRIPE_VERSION
            return {"has_more": False, "data": [{"id": "in_1", "charge": "ch_sub"}, {"id": "in_2", "charge": None}]}
        assert "expand[]" not in params and params["_stripe_version"] == stripe.FEE_STRIPE_VERSION
        return {"has_more": False, "data": [sub, one_off, billing, radar]}

    rows, split = stripe.split_fees(get, ["2026-10-01"])
    assert split == "invoice_charges"
    assert rows[0]["fee_usd"] == 5.75 and rows[0]["subscription_fee_usd"] == 3.7
    # The invoice window opens a lookback before the fee window (charges retry late).
    midnight = int(dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc).timestamp())
    lookback = stripe.INVOICE_LOOKBACK_DAYS + stripe.RECOGNITION_HISTORY_DAYS
    assert calls[0][1]["created[gte]"] == midnight - lookback * 86400
    # The fee pull reaches back the recognition history too (annual periods started earlier).
    fee_call = next(params for path, params in calls if path == "/balance_transactions")
    assert fee_call["created[gte]"] == midnight - stripe.RECOGNITION_HISTORY_DAYS * 86400
    # Neither invoice carried line periods, so the subscription fee is recognized on its day.
    assert rows[0]["subscription_fee_recognized_usd"] == 3.7


def test_subscription_split_falls_back_to_expanded_charges_then_unavailable(stripe):
    day = epoch("2026-10-01")
    expanded = dict(txn(day, 300, 10000), source={"id": "ch_1", "invoice": "in_1"})

    def denied(path, **params):
        if path == "/invoices" or ("expand[]" in params and denied.expand_denied):
            raise urllib.error.HTTPError("u", 403, "b", {}, None)
        return {"has_more": False, "data": [expanded]}

    denied.expand_denied = False
    rows, split = stripe.split_fees(denied, ["2026-10-01"])
    assert split == "expanded_source" and rows[0]["subscription_fee_usd"] == 3.0
    denied.expand_denied = True
    rows, split = stripe.split_fees(denied, ["2026-10-01"])
    assert split == "unavailable" and "subscription_fee_usd" not in rows[0]


def test_fee_shape_failure_is_sanitized(stripe):
    with pytest.raises(stripe.FeeUnavailable) as error:
        stripe.aggregate_fees(
            lambda path, **params: {"object": "list", "data": [{"created": "PRIVATE"}]}, ["2026-10-01"]
        )
    assert "PRIVATE" not in str(error.value)


def test_loader_dark_when_skipped_and_strict_when_ready(stripe, tmp_path):
    loader = load("load_bigquery")
    ensured, replaced = [], []

    def replace(name, rows, dates):
        replaced.append((name, rows, dates))
        return len(rows)

    (tmp_path / "stripe_fee_daily.json").write_text('{"status":"skipped","reason":"permission_unavailable"}')
    assert loader.load_stripe_fees(tmp_path, "run-1", "t", ensured.append, replace) == {}
    assert ensured == [] and replaced == []

    rows = [
        {
            "date": "2026-10-01",
            "fee_usd": -1.25,
            "volume_usd": 0,
            "transaction_count": 1,
            "foreign_transaction_count": 0,
        },
        {
            "date": "2026-10-02",
            "fee_usd": 4.4,
            "volume_usd": 190.0,
            "transaction_count": 2,
            "foreign_transaction_count": 0,
        },
    ]
    (tmp_path / "stripe_fee_daily.json").write_text(
        json.dumps({"status": "ready", "start": "2026-10-01", "end": "2026-10-02", "rows": rows})
    )
    result = loader.load_stripe_fees(tmp_path, "run-2", "t", ensured.append, replace)
    assert ensured == ["stripe_fee_daily"]
    assert replaced[0][0] == "stripe_fee_daily"
    assert replaced[0][1][0]["fee_usd"] == -1.25  # a day net of an explicitly represented fee return stays negative
    assert replaced[0][1][0]["run_id"] == "run-2"
    assert replaced[0][2] == ["2026-10-01", "2026-10-02"]

    (tmp_path / "stripe_fee_daily.json").write_text(
        json.dumps(
            {
                "status": "ready",
                "start": "2026-10-01",
                "end": "2026-10-02",
                "rows": rows
                + [
                    {
                        "date": "2099-01-01",
                        "fee_usd": 1,
                        "volume_usd": 1,
                        "transaction_count": 1,
                        "foreign_transaction_count": 0,
                    }
                ],
            }
        )
    )
    with pytest.raises(SystemExit, match="invalid Stripe fee aggregate"):
        loader.load_stripe_fees(tmp_path, "run-3", "t", ensured.append, replace)


def test_standalone_billing_fee_debit_counts_as_fee_and_subscription(stripe):
    day = epoch("2026-10-01")
    debit = dict(txn(day, 0, -5000, type_="stripe_fee", fee_details=[]), description="Billing - Usage Fee")
    credit = dict(txn(day + 1, 0, 100, type_="stripe_fee", fee_details=[]), description="Radar refund")
    page = {"has_more": False, "data": [debit, credit]}
    rows = stripe.aggregate_fees(lambda path, **params: page, ["2026-10-01"], set(), split=True)
    assert rows[0]["fee_usd"] == 49.0 and rows[0]["subscription_fee_usd"] == 50.0


def test_loader_rejects_a_ready_artifact_with_a_missing_or_duplicate_day(stripe, tmp_path):
    loader = load("load_bigquery")
    row = {"date": "2026-10-02", "fee_usd": 1, "volume_usd": 0, "transaction_count": 1, "foreign_transaction_count": 0}
    for rows in ([row], [row, dict(row)]):
        (tmp_path / "stripe_fee_daily.json").write_text(
            json.dumps({"status": "ready", "start": "2026-10-01", "end": "2026-10-02", "rows": rows})
        )
        with pytest.raises(SystemExit, match="one row per window day"):
            loader.load_stripe_fees(tmp_path, "r", "t", lambda _: None, lambda *a: 0)


def invoice(charge, start_day, days):
    start = int(dt.datetime.fromisoformat(start_day + "T00:00:00+00:00").timestamp())
    line = {"period": {"start": start, "end": start + days * 86400}}
    return {"id": "in_" + charge, "charge": charge, "lines": {"data": [line]}}


def test_subscription_fee_is_recognized_over_the_period_it_paid_for(stripe):
    """David 2026-12-04: an annual plan's upfront fee is spread over its year, a monthly
    plan's over its month (the MRR basis); the cash columns still carry the charge day."""
    window = ["2026-12-01", "2026-12-02", "2026-12-03"]
    annual = dict(txn(epoch("2026-12-02"), 36500, 1000000), source="ch_year")
    monthly = dict(txn(epoch("2026-12-02"), 3000, 20000), source="ch_month")
    # An annual charge from before the window still lands its daily slice in it.
    earlier = dict(txn(epoch("2026-10-20"), 73000, 2000000), source="ch_old")
    # A charge before RECOGNITION_FROM keeps cash timing: its fee sits on an older,
    # unrestated ledger day already, so it adds no slices here (never counted twice).
    legacy = dict(txn(epoch("2026-10-01"), 36500, 1000000), source="ch_legacy")
    invoices = [invoice("ch_year", "2026-12-02", 365), invoice("ch_month", "2026-12-02", 30)]
    invoices.append(invoice("ch_old", "2026-10-20", 365))
    invoices.append(invoice("ch_legacy", "2026-10-01", 365))

    def get(path, **params):
        if path == "/invoices":
            return {"has_more": False, "data": invoices}
        return {"has_more": False, "data": [legacy, earlier, annual, monthly]}

    rows, split = stripe.split_fees(get, window)
    assert split == "invoice_charges"
    by_day = {row["date"]: row for row in rows}
    # Cash: the window days only, the whole fee on the charge day.
    assert by_day["2026-12-02"]["subscription_fee_usd"] == 395.0
    assert by_day["2026-12-01"]["fee_usd"] == 0 and by_day["2026-12-01"]["transaction_count"] == 0
    # Recognized: $730/365 = $2/day from 10-20 (none from the 10-01 legacy charge), then +$1/day (annual) and +$1/day (monthly).
    assert by_day["2026-12-01"]["subscription_fee_recognized_usd"] == 2.0
    assert by_day["2026-12-02"]["subscription_fee_recognized_usd"] == 4.0
    assert by_day["2026-12-03"]["subscription_fee_recognized_usd"] == 4.0


def test_an_implausible_invoice_period_books_on_the_charge_day(stripe):
    """A custom or backdated invoice must not blank the whole fee leg."""
    charge = dict(txn(epoch("2026-12-01"), 500, 10000), source="ch_1")

    def get(path, **params):
        if path == "/invoices":
            return {"has_more": False, "data": [invoice("ch_1", "2026-01-01", 800)]}
        return {"has_more": False, "data": [charge]}

    rows, split = stripe.split_fees(get, ["2026-12-01"])
    assert split == "invoice_charges" and rows[0]["subscription_fee_recognized_usd"] == 5.0


def test_loader_requires_the_recognized_column_exactly_with_invoice_periods(stripe, tmp_path, monkeypatch):
    loader = load("load_bigquery")
    row = {
        "date": "2026-12-01",
        "fee_usd": 5.0,
        "subscription_fee_usd": 5.0,
        "subscription_fee_recognized_usd": 1.5,
        "volume_usd": 100.0,
        "transaction_count": 1,
        "foreign_transaction_count": 0,
    }
    artifact = {
        "status": "ready",
        "start": "2026-12-01",
        "end": "2026-12-01",
        "split": "invoice_charges",
        "rows": [row],
    }
    (tmp_path / "stripe_fee_daily.json").write_text(json.dumps(artifact))
    loaded = []
    result = loader.load_stripe_fees(
        tmp_path,
        "run",
        "2026-12-04T00:00:00Z",
        lambda name: None,
        lambda name, rows, dates: loaded.extend(rows) or len(rows),
    )
    assert result == {"stripe_fee_daily": 1} and loaded[0]["subscription_fee_recognized_usd"] == 1.5
    del row["subscription_fee_recognized_usd"]
    (tmp_path / "stripe_fee_daily.json").write_text(json.dumps(artifact))
    with pytest.raises(SystemExit):
        loader.load_stripe_fees(tmp_path, "run", "t", lambda name: None, lambda *a: 0)


def test_recognized_fee_needs_invoice_periods(stripe):
    """The expanded-charge fallback has no periods: no recognized column, never a guess."""
    expanded = dict(txn(epoch("2026-10-01"), 300, 10000), source={"id": "ch_1", "invoice": "in_1"})

    def get(path, **params):
        if path == "/invoices":
            raise urllib.error.HTTPError("u", 403, "b", {}, None)
        return {"has_more": False, "data": [expanded]}

    rows, split = stripe.split_fees(get, ["2026-10-01"])
    assert split == "expanded_source" and "subscription_fee_recognized_usd" not in rows[0]


def test_recognized_fees_never_load_over_cash_timed_days(stripe):
    """Panel F1: a run whose first recognized day is after RECOGNITION_FROM must find every
    earlier day since the cutover already restated, or fail naming the backfill."""
    loader = load("load_bigquery")
    note = "fees on subscription-invoice charges plus Stripe Billing fees (ruling g), spread over the billing period"
    rows = [{"date": "2026-12-03", "line": "stripe_fees_subscription", "note": note}]
    queries = []

    def query(sql, n=0):
        queries.append(sql)
        return [{"n": query.n}]

    query.n = 0
    loader.check_recognition_boundary(rows, query)
    assert "DATE('%s')" % stripe.RECOGNITION_FROM in queries[0] and "DATE('2026-12-03')" in queries[0]
    query.n = 3
    with pytest.raises(SystemExit, match="spend backfill"):
        loader.check_recognition_boundary(rows, query)
    # The backfill itself starts at or before the cutover: no query, no refusal.
    queries.clear()
    early = [dict(rows[0], date="2026-10-05")] + rows
    loader.check_recognition_boundary(early, query)
    # Cash-timed rows (no invoice periods) are never checked.
    loader.check_recognition_boundary([dict(rows[0], note="on the charge day")], query)
    assert queries == []


def billing_fee(day, cents, description):
    """A standalone Stripe Billing fee row: fee 0, the cost is the balance debit."""
    return dict(txn(epoch(day), 0, -cents, type_="stripe_fee", fee_details=[]), description=description)


def days_between(first, last):
    start, end = dt.date.fromisoformat(first), dt.date.fromisoformat(last)
    return [(start + dt.timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


def recognized_by_day(stripe, rows_, window, invoices=()):
    def get(path, **params):
        if path == "/invoices":
            return {"has_more": False, "data": list(invoices)}
        return {"has_more": False, "data": rows_}

    rows, split = stripe.split_fees(get, window)
    assert split == "invoice_charges"
    return {row["date"]: row for row in rows}


@pytest.mark.parametrize(
    "description,days",
    [
        ("Billing - Usage Fee (2026-11-01 - 2026-11-30)", 30),
        ("Billing - Usage Fee (2026-10-01 - 2026-10-31)", 31),
        ("Billing - Usage Fee (2026-02-01 – 2026-02-28)", 28),
        ("Billing (2028-02-01 to 2028-02-29)", 29),
        ("Billing - Usage Fee (2026-11)", 30),
        ("Billing - Usage Fee (2026-12)", 31),
        ("Billing - Usage Fee (2028-02)", 29),
        ("Billing - Usage Fee", None),  # no cycle named
        ("Billing - Usage Fee (2026-13)", None),  # malformed month
        ("Billing - Usage Fee (2026-11-31 - 2026-12-30)", None),  # malformed day
        ("Billing - Usage Fee (2026-11-30 - 2026-11-01)", None),  # reversed range
        ("Billing - Usage Fee (2026-01-01 - 2026-12-31)", None),  # longer than a monthly cycle
        ("Billing - Usage Fee (2026-11-05 - 2026-11-05)", 1),  # a one-day cycle stays on its day
    ],
)
def test_billing_cycle_days_reads_only_a_named_monthly_cycle(stripe, description, days):
    assert stripe.billing_cycle_days(description) == days


def test_monthly_billing_fee_is_spread_over_a_cycle_from_its_posting_day(stripe):
    """The Dec 1 shape: November's Billing fee posts on Dec 1. Its cash stays on Dec 1;
    the recognized figure carries 1/30 a day from Dec 1, never 100% on one day and never
    on November days the ledger has already assembled."""
    window = days_between("2026-11-28", "2026-12-31")
    fee = billing_fee("2026-12-01", 9000, "Billing - Usage Fee (2026-11-01 - 2026-11-30)")
    by_day = recognized_by_day(stripe, [fee], window)
    assert by_day["2026-12-01"]["subscription_fee_usd"] == 90.0  # cash timing unchanged
    assert by_day["2026-12-01"]["fee_usd"] == 90.0
    assert by_day["2026-12-02"]["subscription_fee_usd"] == 0.0
    for day in days_between("2026-12-01", "2026-12-30"):
        assert by_day[day]["subscription_fee_recognized_usd"] == 3.0
    for day in ("2026-11-28", "2026-11-29", "2026-11-30", "2026-12-31"):
        assert by_day[day]["subscription_fee_recognized_usd"] == 0.0
    total = sum(row["subscription_fee_recognized_usd"] for row in by_day.values())
    assert round(total, 6) == 90.0  # conserved: counted exactly once


def test_billing_fee_posted_before_the_window_lands_its_remaining_slices(stripe):
    """October's fee posted Nov 1 (31-day cycle, month form) reaches into a window that
    opens Nov 20 through the recognition history; the cash columns never see it."""
    window = days_between("2026-11-20", "2026-12-05")
    fee = billing_fee("2026-11-01", 6200, "Billing - Usage Fee (2026-10)")
    by_day = recognized_by_day(stripe, [fee], window)
    for day in days_between("2026-11-20", "2026-12-01"):
        assert by_day[day]["subscription_fee_recognized_usd"] == 2.0
        assert by_day[day]["subscription_fee_usd"] == 0.0
    assert by_day["2026-12-02"]["subscription_fee_recognized_usd"] == 0.0


def test_billing_fee_without_a_cycle_stays_on_its_posting_day(stripe):
    window = days_between("2026-12-01", "2026-12-03")
    fees = [
        billing_fee("2026-12-01", 9000, "Billing - Usage Fee"),
        billing_fee("2026-12-02", 1500, "Billing - Usage Fee (2026-01-01 - 2026-12-31)"),
    ]
    by_day = recognized_by_day(stripe, fees, window)
    assert by_day["2026-12-01"]["subscription_fee_recognized_usd"] == 90.0
    assert by_day["2026-12-02"]["subscription_fee_recognized_usd"] == 15.0
    assert by_day["2026-12-03"]["subscription_fee_recognized_usd"] == 0.0


def test_billing_fee_before_recognition_from_keeps_cash_timing(stripe):
    """A Billing fee posted before RECOGNITION_FROM already sits on an older, unrestated
    ledger day: spreading it too would count it twice across the boundary."""
    posted = (dt.date.fromisoformat(stripe.RECOGNITION_FROM) - dt.timedelta(days=1)).isoformat()
    after = (dt.date.fromisoformat(stripe.RECOGNITION_FROM) + dt.timedelta(days=1)).isoformat()
    fee = billing_fee(posted, 3100, "Billing - Usage Fee (2026-09-01 - 2026-09-30)")
    by_day = recognized_by_day(stripe, [fee], [posted, stripe.RECOGNITION_FROM, after])
    assert by_day[posted]["subscription_fee_recognized_usd"] == 31.0
    assert by_day[stripe.RECOGNITION_FROM]["subscription_fee_recognized_usd"] == 0.0
    assert by_day[after]["subscription_fee_recognized_usd"] == 0.0


def test_billing_fee_credit_is_spread_with_its_sign(stripe):
    window = days_between("2026-12-01", "2026-12-31")
    debit = billing_fee("2026-12-01", 9300, "Billing - Usage Fee (2026-11-01 - 2026-11-30)")
    credit = billing_fee("2026-12-01", -3100, "Billing - Usage Fee credit (2026-12)")  # positive amount: returned
    by_day = recognized_by_day(stripe, [debit, credit], window)
    assert by_day["2026-12-01"]["subscription_fee_usd"] == 62.0
    assert by_day["2026-12-01"]["subscription_fee_recognized_usd"] == 3.1 - 1.0
    assert by_day["2026-12-31"]["subscription_fee_recognized_usd"] == -1.0
    assert round(sum(row["subscription_fee_recognized_usd"] for row in by_day.values()), 6) == 62.0


def test_non_billing_standalone_fees_never_enter_the_recognized_figure(stripe):
    """Radar, Tax and FX fees are the non-software memo, cycle or not."""
    window = days_between("2026-12-01", "2026-12-02")
    radar = billing_fee("2026-12-01", 500, "Radar (2026-11-01 - 2026-11-30)")
    tax = dict(billing_fee("2026-12-01", 700, "Automatic Taxes (2026-11)"), type="tax_fee")
    by_day = recognized_by_day(stripe, [radar, tax], window)
    assert by_day["2026-12-01"]["fee_usd"] == 12.0
    assert by_day["2026-12-01"]["subscription_fee_usd"] == 0.0
    assert all(row["subscription_fee_recognized_usd"] == 0.0 for row in by_day.values())


def test_billing_fee_spreads_alongside_invoice_charges(stripe):
    """A Billing fee and an invoice charge on the same day each follow their own period."""
    window = days_between("2026-12-01", "2026-12-31")
    charge = dict(txn(epoch("2026-12-01"), 3100, 20000), source="ch_month")
    fee = billing_fee("2026-12-01", 6000, "Billing - Usage Fee (2026-11-01 - 2026-11-30)")
    by_day = recognized_by_day(stripe, [charge, fee], window, [invoice("ch_month", "2026-12-01", 31)])
    assert by_day["2026-12-01"]["subscription_fee_usd"] == 91.0
    assert by_day["2026-12-01"]["subscription_fee_recognized_usd"] == 1.0 + 2.0
    assert by_day["2026-12-31"]["subscription_fee_recognized_usd"] == 1.0


def test_billing_fee_counts_are_logged_without_amounts_or_descriptions(stripe, capsys):
    window = days_between("2026-12-01", "2026-12-02")
    fees = [
        billing_fee("2026-12-01", 9000, "Billing - Usage Fee (2026-11-01 - 2026-11-30)"),
        billing_fee("2026-12-01", 4242, "Billing - Usage Fee"),
    ]
    recognized_by_day(stripe, fees, window)
    err = capsys.readouterr().err
    assert "Stripe Billing fees: 1 spread over their cycle, 1 on their posting day" in err
    assert "Usage Fee" not in err and "42.42" not in err


def test_expanded_source_fallback_never_spreads_billing_fees(stripe):
    """Without invoice periods there is no recognized column at all, Billing fee or not."""
    fee = billing_fee("2026-12-01", 9000, "Billing - Usage Fee (2026-11-01 - 2026-11-30)")

    def get(path, **params):
        if path == "/invoices":
            raise urllib.error.HTTPError("u", 403, "b", {}, None)
        return {"has_more": False, "data": [fee]}

    rows, split = stripe.split_fees(get, ["2026-12-01"])
    assert split == "expanded_source"
    assert rows[0]["subscription_fee_usd"] == 90.0 and "subscription_fee_recognized_usd" not in rows[0]
