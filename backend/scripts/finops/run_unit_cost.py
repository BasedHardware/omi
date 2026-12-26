#!/usr/bin/env python3
"""One entrypoint for the daily Omi unit-cost job: pull -> assemble -> validate -> load.

  run_unit_cost.py --date 2026-09-07 [--backfill-from 2026-09-01] [--load]

What it does, in order:
  1. picks a run directory and records a manifest (window, identities, settlement)
  2. pulls the raw inputs for the window (GCP billing export, gateway ledger, users snapshot,
     hourly_usage transcription seconds, Prometheus VAD hours + per-provider speech seconds,
     OpenAI/Anthropic invoices, Stripe subscription book, PostHog DAU, the Soniox org-balance
     snapshot and the Modulate modelled volume line)
  3. assembles the allocation (backend/scripts/finops/assemble_unit_cost.py)
  4. validates: every variable pool must reconcile within --recon-tolerance-pct, the window
     must be settled, and no raw uid may appear in any output
  5. optionally loads BigQuery `based-hardware.omi_finops`, idempotently per date

Identities: every READ runs as read-only-bot-account@based-hardware; only the BigQuery load
runs as finops-writer@based-hardware, and it refuses to run under any other account.

Settlement: the GCP billing export lands a usage day over the following ~48 h, so a date is
only treated as settled at D-2. `--date` defaults to today-2. Unsettled dates can still be
computed with --allow-unsettled; the rows carry inputs_settled=false.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import uuid

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
from database.firestore_target import PROD_DATABASE, PROD_PROJECT, resolve_database_id  # noqa: E402

AUTH_MODE = os.environ.get("FINOPS_AUTH", "local")  # 'local' (laptop cron) | 'cloudrun'
if AUTH_MODE == "cloudrun":
    import cloudrun as gcpauth  # noqa: E402

    FIRESTORE_PROJECT = gcpauth.firestore_project()
else:
    import gcpauth  # noqa: E402

    FIRESTORE_PROJECT = gcpauth.PROJECT
import pull_vendor_balance  # noqa: E402

RUN_ROOT = pathlib.Path(
    os.environ.get("FINOPS_RUN_ROOT", os.environ.get("SCRATCH_ROOT", "/Volumes/scratch") + "/finops-runs")
)
SETTLEMENT_LAG_DAYS = 2


def firestore_database() -> str:
    """The Firestore database every pull in this run reads; recorded in the run manifest."""
    database = resolve_database_id(FIRESTORE_PROJECT)
    if FIRESTORE_PROJECT == PROD_PROJECT and database != PROD_DATABASE:
        raise SystemExit(f"FinOps requires Firestore database {PROD_DATABASE}")
    return database


def pull_log_tail(log: pathlib.Path, n: int = 80) -> str:
    """Last lines of a pull log. Child stderr is redirected here, so Cloud Logging
    never sees a provider failure unless we copy this tail onto our own stderr."""
    try:
        lines = log.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


# Bounded tokens this job may copy into Cloud Logging for a balance skip: the
# puller's own vocabulary plus orchestrator-local states. Anything else in the
# artifact is reported as `reason_unrecognized`, never echoed.
def vendor_balance_skip(raw: pathlib.Path) -> tuple[str, int | None] | None:
    """Bounded skip reason from the balance artifact; None when ready or absent.

    Only a fixed token (and an integer HTTP status) leaves this function, so a
    tampered or unexpected artifact can never inject free text into the log.
    """
    path = raw / "vendor_balance_snapshot.json"
    if not path.exists():
        return None
    try:
        document = json.loads(path.read_text())
    except (OSError, ValueError):
        return ("artifact_unreadable", None)
    if not isinstance(document, dict) or document.get("status") != "skipped":
        return None
    reason = document.get("reason")
    # A JSON array/object reason is unhashable: membership would raise TypeError
    # and abort the daily job. Type-check first so any non-string is bounded.
    if not isinstance(reason, str) or reason not in pull_vendor_balance.SKIP_REASONS:
        return ("reason_unrecognized", None)
    status = document.get("http_status")
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
        status = None
    return (reason, status)


def log_vendor_balance_skip(raw: pathlib.Path, skipped: set[str]) -> None:
    """Surface the balance skip reason in Cloud Logging (pull.log is ephemeral)."""
    skip = vendor_balance_skip(raw)
    if skip:
        reason, http_status = skip
        sys.stderr.write(
            "WARNING: Soniox balance snapshot skipped: %s%s; see pull.log\n"
            % (reason, " http_status=%d" % http_status if http_status is not None else "")
        )
    elif "balance" not in skipped and not (raw / "vendor_balance_snapshot.json").exists():
        sys.stderr.write("WARNING: Soniox balance snapshot skipped: artifact_missing; see pull.log\n")


def sh(argv: list[str], log: pathlib.Path, label: str, required: bool = True) -> bool:
    t0 = time.time()
    sys.stderr.write("[%s] %s\n" % (label, " ".join(str(x) for x in argv)))
    with open(log, "a") as fh:
        fh.write("\n===== %s: %s\n" % (label, " ".join(str(x) for x in argv)))
        fh.flush()
        offset = fh.tell()
        p = subprocess.run([sys.executable] + argv, stdout=fh, stderr=subprocess.STDOUT)
    with open(log) as fh:
        fh.seek(offset)
        for line in fh:
            if line.startswith("WARNING:"):
                sys.stderr.write(line)
    ok = p.returncode == 0
    sys.stderr.write("[%s] %s in %.0fs\n" % (label, "ok" if ok else "FAILED rc=%d" % p.returncode, time.time() - t0))
    if not ok and required:
        tail = pull_log_tail(log)
        sys.stderr.write("FINOPS PULL FAILED %s rc=%d; last pull.log lines follow\n%s\n" % (label, p.returncode, tail))
        raise SystemExit("required pull %s failed; see %s" % (label, log))
    return ok


# Pulls a spend-only run never makes: they feed only the per-user allocation.
# `stt` is pull_hourly_usage.py, a Firestore collection-group scan; measured STT dollars come
# from pull_providers.py (stt_vendor_cost_daily.json).
SPEND_ONLY_SKIP = {"ledger", "users", "stt", "balance", "posthog"}
# --book-only pulls the Stripe book and nothing else.
BOOK_ONLY_SKIP = {"gcp", "ledger", "users", "stt", "prom", "modulate", "providers", "mercury", "balance", "posthog"}
SPEND_ONLY_RUN_PREFIX = "spend-only_"
# The fixed 90-day Mercury and Stripe windows ending at --date must cover 30 posted days
# before the first date, so one spend-only run prices at most 60 days (cloudrun_entry too).
SPEND_ONLY_MAX_DAYS = 60


def daterange(a: str, b: str) -> list[str]:
    d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    return [(d0 + dt.timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]


def check_no_raw_uids(paths: list[pathlib.Path]) -> None:
    """Outputs may only carry sha256[:16] hashes.

    Two checks. Structural: every value in a `uid_hash` column must be exactly 16 lowercase
    hex characters (or the `anonymous` sentinel the gateway writes when an attempt carries no
    uid). Generic: no long token that looks like a Firebase uid (>=20 characters, >=3 letters
    and >=1 digit) may appear anywhere. A long run of digits is a float and a single-letter
    exponent is scientific notation, so neither is flagged.
    """
    hashish = re.compile(r"^([0-9a-f]{16}|anonymous)$")
    uidish = re.compile(
        r"\b(?=[0-9A-Za-z_-]{20,}\b)(?=(?:[^A-Za-z\s,]*[A-Za-z]){3})(?=[^\s,]*[0-9])[0-9A-Za-z_-]{20,}\b"
    )
    bad = []
    for p in paths:
        if not p.exists():
            continue
        if p.suffix == ".csv":
            with open(p, newline="") as fh:
                for i, row in enumerate(csv.DictReader(fh)):
                    if i > 200000:
                        break
                    v = row.get("uid_hash")
                    if v is not None and not hashish.match(v):
                        bad.append("%s:%d uid_hash=%r" % (p.name, i + 2, v[:12]))
                        break
        with open(p, errors="ignore") as fh:
            for i, line in enumerate(fh):
                if i > 20000:
                    break
                m = uidish.search(line)
                if m:
                    bad.append("%s:%d %s..." % (p.name, i + 1, m.group()[:10]))
                    break
    if bad:
        raise SystemExit("possible raw identifiers in outputs: %s" % "; ".join(bad))


def validate(derived: pathlib.Path, raw: pathlib.Path, tol_pct: float, dates: list[str]) -> list[dict]:
    recon = list(csv.DictReader(open(derived / "unit_cost_reconciliation.csv")))
    variable = {
        "shared_gcp",
        "shared_gcp_activity",
        "audio_pipeline_gcp",
        "vertex_paygo",
        "desktop_pools",
        "vertex_pt_fixed",
        "llm_openai",
        "llm_anthropic",
        "stt_vendor_low",
        "gcp_total_export",
        "one_time",
    }
    # Measured STT pools are absent: those rows publish the invoice itself and
    # carry a null delta, so they are not a pool-versus-allocation check.
    failures = []
    for r in recon:
        if r["pool"] not in variable:
            continue
        if abs(float(r["delta_pct"])) > tol_pct:
            failures.append(r)
    if failures:
        for r in failures:
            sys.stderr.write(
                "RECON FAIL %s %s pool=%.2f allocated=%.2f delta=%.4f%%\n"
                % (r["date"], r["pool"], float(r["pool_usd"]), float(r["allocated_usd"]), float(r["delta_pct"]))
            )
        raise SystemExit("reconciliation outside %.2f%% on %d rows" % (tol_pct, len(failures)))
    got = sorted({r["date"] for r in csv.DictReader(open(derived / "unit_cost_long.csv"))})
    missing = [d for d in dates if d not in got]
    if missing:
        raise SystemExit("no allocated rows for %s" % ", ".join(missing))
    check_no_raw_uids(
        [
            derived / "unit_cost_long.csv",
            derived / "user_day_allocated.csv",
            raw / "ledger_user_daily.csv",
            raw / "users_active_30d.csv",
            raw / "stt_usage_daily.csv",
            raw / "stripe_trial_windows.json",
        ]
    )
    return recon


def settlement_frontier(raw: pathlib.Path) -> str | None:
    p = raw / "gcp_recon.json"
    if not p.exists():
        return None
    ends = [r.get("max_usage_end_time") for r in json.load(open(p)) if r.get("max_usage_end_time")]
    return max(ends) if ends else None


def main() -> None:
    today = dt.datetime.now(dt.timezone.utc).date()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--date",
        default=(today - dt.timedelta(days=SETTLEMENT_LAG_DAYS)).isoformat(),
        help="last usage day, inclusive. Default: today-%d (the settlement frontier)." % SETTLEMENT_LAG_DAYS,
    )
    ap.add_argument("--backfill-from", default=None, help="first usage day, inclusive. Default: --date.")
    ap.add_argument("--load", action="store_true", help="load BigQuery omi_finops (finops-writer SA)")
    ap.add_argument("--run-dir", default=None)
    ap.add_argument(
        "--cohort-window-start",
        default=None,
        help="pin the date from which a users-snapshot last_active_at_* counts as 'on that platform'. "
        "Omit for the default trailing window, which is the same definition for every usage day "
        "whether it is computed alone or inside a backfill.",
    )
    ap.add_argument("--cohort-lookback-days", type=int, default=7)
    ap.add_argument("--reuse-raw", action="store_true", help="skip the pulls and use the run dir as-is")
    ap.add_argument(
        "--skip",
        default="",
        help="comma-separated pulls to skip: gcp,ledger,users,stt,prom,modulate,providers,mercury,stripe,balance,posthog",
    )
    ap.add_argument(
        "--spend-only",
        action="store_true",
        help="spend ledger only (backfill): pull gcp, stt, prom, modulate, providers, mercury and stripe; "
        "assemble and load spend_daily and its source tables; no users snapshot, gateway ledger, Firestore, "
        "PostHog, unit-cost allocation or plan-revenue rows",
    )
    ap.add_argument(
        "--book-only",
        action="store_true",
        help="Stripe plan book only: pull stripe and (with --load) write that date's plan_revenue_daily "
        "rows under today's snapshot_date. The daily job runs it first, so a later failure keeps the snapshot",
    )
    ap.add_argument("--recon-tolerance-pct", type=float, default=0.5)
    ap.add_argument("--allow-unsettled", action="store_true")
    a = ap.parse_args()
    try:
        firestore_database()
    except ValueError as error:
        ap.error(str(error))

    start = a.backfill_from or a.date
    end = a.date
    if start > end:
        raise SystemExit("--backfill-from %s is after --date %s" % (start, end))
    frontier = (today - dt.timedelta(days=SETTLEMENT_LAG_DAYS)).isoformat()
    if end > frontier and not a.allow_unsettled:
        raise SystemExit(
            "%s is not settled yet (frontier %s at D-%d); pass --allow-unsettled to compute anyway"
            % (end, frontier, SETTLEMENT_LAG_DAYS)
        )
    dates = daterange(start, end)
    if a.book_only and (a.spend_only or start != end):
        raise SystemExit("--book-only takes one --date and no --spend-only/--backfill-from")
    prefix = "spend-only_" if a.spend_only else "book-only_" if a.book_only else ""
    run_id = prefix + "%s_%s_%s" % (start, end, uuid.uuid4().hex[:8])
    run = pathlib.Path(a.run_dir) if a.run_dir else RUN_ROOT / ("%s_%s" % (start, end))
    raw, derived = run / "raw", run / "derived"
    raw.mkdir(parents=True, exist_ok=True)
    log = run / "pull.log"
    skip = {s.strip() for s in a.skip.split(",") if s.strip()}
    if a.book_only:
        skip |= BOOK_ONLY_SKIP
    if a.spend_only:
        skip |= SPEND_ONLY_SKIP
        if len(dates) > SPEND_ONLY_MAX_DAYS:
            raise SystemExit(
                "--spend-only covers at most %d days: the 90-day Mercury and Stripe pulls end at --date"
                % SPEND_ONLY_MAX_DAYS
            )
    t0 = time.time()

    if not a.reuse_raw:
        if "gcp" not in skip:
            sh(
                [str(HERE / "pull_gcp.py"), "--start", start, "--end", end, "--raw", str(raw)]
                + (["--spend-only"] if a.spend_only else []),
                log,
                "gcp",
            )
        if "ledger" not in skip:
            for f in ("ledger_agg_daily.csv", "ledger_user_daily.csv", "ledger_daily_totals.csv"):
                (raw / f).unlink(missing_ok=True)  # pull_ledger appends; never double-count a rerun
            sh(
                [str(HERE / "pull_ledger.py"), "--project", FIRESTORE_PROJECT, "--out", str(raw), "--dates"] + dates,
                log,
                "ledger",
            )
        if "users" not in skip:
            sh([str(HERE / "pull_users.py"), "--raw", str(raw)], log, "users")
        if "stt" not in skip:
            sh([str(HERE / "pull_hourly_usage.py"), "--start", start, "--end", end, "--raw", str(raw)], log, "stt")
        if "prom" not in skip:
            sh([str(HERE / "pull_prometheus.py"), "--start", start, "--end", end, "--raw", str(raw)], log, "prom")
        if "modulate" not in skip and "prom" not in skip:
            # measured-volume modelled line; derives from the prom artifact above
            sh(
                [str(HERE / "pull_modulate_modelled.py"), "--start", start, "--end", end, "--raw", str(raw)],
                log,
                "modulate",
                required=False,
            )
        if "providers" not in skip:
            sh([str(HERE / "pull_providers.py"), "--start", start, "--end", end, "--raw", str(raw)], log, "providers")
        if "mercury" not in skip:
            sh([str(HERE / "pull_mercury.py"), "--end", end, "--raw", str(raw)], log, "mercury")
        if "stripe" not in skip:
            sh(
                [str(HERE / "pull_stripe.py"), "--raw", str(raw), "--end", end, "--trial-start", start]
                # Spend-only never rewrites mrr_usd, so no paying sub is double-counted (F1/F2).
                + (["--no-exclude-paying-book"] if a.spend_only else []),
                log,
                "stripe",
                required=False,
            )
        if "balance" not in skip:
            sh(
                [str(HERE / "pull_vendor_balance.py"), "--raw", str(raw)],
                log,
                "balance",
                required=False,
            )
        if "posthog" not in skip:
            # denominator colour only; the allocation does not depend on it
            nxt = (dt.date.fromisoformat(end) + dt.timedelta(days=1)).isoformat()
            sh(
                [str(HERE / "posthog_dau.py"), start, nxt, str(raw / "posthog_dau_daily.csv")],
                log,
                "posthog",
                required=False,
            )

    # Provider stderr normally stays in pull.log. Surface optional skips in Cloud Logging too.
    stt_invoice = raw / "stt_vendor_cost_daily.json"
    if stt_invoice.exists():
        stt_payload = json.loads(stt_invoice.read_text())
        skipped = stt_payload.get("skipped", [])
        for provider in ("soniox", "deepgram"):
            if provider in skipped:
                sys.stderr.write("WARNING: %s measured STT unavailable; see pull.log\n" % provider)
            if provider in (stt_payload.get("incomplete") or {}):
                sys.stderr.write(
                    "WARNING: %s measured STT incomplete; unclassified line items; see pull.log\n" % provider
                )

    mercury_invoice = raw / "mercury_vendor_spend_daily.json"
    if mercury_invoice.exists() and json.loads(mercury_invoice.read_text()).get("status") == "skipped":
        sys.stderr.write("WARNING: Mercury vendor spend unavailable; see pull.log\n")

    stripe_fees = raw / "stripe_fee_daily.json"
    if stripe_fees.exists() and json.loads(stripe_fees.read_text()).get("status") == "skipped":
        sys.stderr.write("WARNING: Stripe fee line unavailable; see pull.log\n")

    stripe_trials = raw / "trial_conversion_daily.json"
    if stripe_trials.exists() and json.loads(stripe_trials.read_text()).get("status") == "skipped":
        sys.stderr.write("WARNING: Stripe trial conversion unavailable; see pull.log\n")

    log_vendor_balance_skip(raw, skip)

    modulate_modelled = raw / "stt_modulate_modelled_daily.json"
    if modulate_modelled.exists() and json.loads(modulate_modelled.read_text()).get("status") == "skipped":
        sys.stderr.write("WARNING: Modulate modelled STT line unavailable; see pull.log\n")

    if a.book_only:
        return book_only(a, raw, run_id, end)
    if a.spend_only:
        return spend_only(a, raw, derived, run, run_id, start, end, frontier, t0)

    cws = a.cohort_window_start
    with open(run / "assembly_output.md", "w") as fh:
        p = subprocess.run(
            [sys.executable, str(HERE / "assemble_unit_cost.py"), str(raw), str(derived), start, end]
            + ([cws] if cws else [])
            + [
                "--settled-through",
                frontier,
                "--cohort-lookback-days",
                str(a.cohort_lookback_days),
            ],
            stdout=fh,
            stderr=subprocess.PIPE,
            text=True,
        )
    if p.returncode != 0:
        sys.stderr.write(p.stderr[-3000:])
        raise SystemExit("assembly failed")

    from assemble_spend_daily import assemble as assemble_spend

    assemble_spend(raw, derived, start, end, frontier)
    recon = validate(derived, raw, a.recon_tolerance_pct, dates)
    manifest = {
        "run_id": run_id,
        "window": [start, end],
        "dates": dates,
        "cohort_window_start": cws or "trailing %dd per usage day" % a.cohort_lookback_days,
        "settled_through": frontier,
        "settlement_frontier_export": settlement_frontier(raw),
        "computed_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "run_dir": str(run),
        # Same resolution as fs.py / pull_ledger.py, which the pulls inherit (SCA-6184).
        "firestore_database": firestore_database(),
        "recon_tolerance_pct": a.recon_tolerance_pct,
        "users_snapshot": (
            json.load(open(raw / "_users_snapshot.json")) if (raw / "_users_snapshot.json").exists() else None
        ),
        "gcp_bytes_billed": (
            json.load(open(raw / "_gcp_pull_stats.json")).get("bytes_billed_total")
            if (raw / "_gcp_pull_stats.json").exists()
            else None
        ),
        "wall_seconds": round(time.time() - t0, 1),
    }
    (run / "run_manifest.json").write_text(json.dumps(manifest, indent=1))

    loaded = None
    if a.load:
        p = subprocess.run(
            [
                sys.executable,
                str(HERE / "load_bigquery.py"),
                "--derived",
                str(derived),
                "--raw",
                str(raw),
                "--run-id",
                run_id,
                "--settled-through",
                frontier,
            ],
            capture_output=True,
            text=True,
        )
        sys.stderr.write(p.stderr)
        if p.returncode != 0:
            raise SystemExit("BigQuery load failed")
        loaded = json.loads(p.stdout)
        manifest["bigquery"] = loaded
        (run / "run_manifest.json").write_text(json.dumps(manifest, indent=1))

    # ---- short stdout summary (this is what the cron job delivers)
    summary = json.load(open(derived / "day_summary.json"))["days"]
    print("Omi unit cost %s..%s  (run %s)" % (start, end, run_id))
    worst = max(
        (
            abs(float(r["delta_pct"]))
            for r in recon
            if r["pool"] not in ("llm_openai_ledger_coverage", "stt_soniox_measured", "stt_deepgram_measured")
            and r["delta_pct"] not in ("", None)
        ),
        default=0.0,
    )
    print(
        "reconciliation: worst |delta| %.4f%% (tolerance %.2f%%)  |  %s"
        % (worst, a.recon_tolerance_pct, "LOADED" if loaded else "not loaded")
    )
    plan_rows = [
        r
        for r in csv.DictReader(open(derived / "unit_cost_long.csv"))
        if r["segment_type"] == "plan" and r["component"] == "gross_total"
    ]
    by_plan = {}
    for r in plan_rows:
        g = by_plan.setdefault(r["segment"], [0.0, 0])
        g[0] += float(r["usd"])
        g[1] += int(r["users"])
    for d in dates:
        s = summary.get(d)
        if not s:
            continue
        print(
            "  %s users %-5d gcp $%-8.0f openai $%-7.0f gross/user-day $%.3f%s"
            % (
                d,
                s["cost_active_users"],
                s["gcp_net_excl_one_time"],
                s["openai_invoice"],
                sum(float(r["usd"]) for r in plan_rows if r["date"] == d)
                / max(1, sum(int(r["users"]) for r in plan_rows if r["date"] == d)),
                "  one-time $%.0f" % s["gcp_one_time"] if s["gcp_one_time"] else "",
            )
        )
    print(
        "  gross $/user-day by plan: "
        + ", ".join("%s %.2f" % (k, v[0] / v[1]) for k, v in sorted(by_plan.items(), key=lambda kv: -kv[1][0])[:8])
    )
    print("  run dir: %s" % run)


def book_only(a, raw, run_id, date) -> None:
    """Write (with --load) only `date`'s Stripe plan book rows; fail when the book was not pulled."""
    if not (raw / "stripe_plan_mrr.json").exists():
        raise SystemExit("Stripe book unavailable; see pull.log")
    if not a.load:
        print("Omi plan book %s  (run %s)  not loaded" % (date, run_id))
        return
    p = subprocess.run(
        [sys.executable, str(HERE / "load_bigquery.py"), "--raw", str(raw), "--run-id", run_id, "--book-only", date],
        capture_output=True,
        text=True,
    )
    sys.stderr.write(p.stderr)
    if p.returncode != 0:
        raise SystemExit("BigQuery book load failed")
    print("Omi plan book %s  (run %s)  LOADED %s" % (date, run_id, json.loads(p.stdout)["rows_loaded"]))


def spend_only(a, raw, derived, run, run_id, start, end, frontier, t0) -> None:
    """Assemble and (with --load) load only the spend ledger for start..end."""
    from assemble_spend_daily import assemble as assemble_spend

    artifact = assemble_spend(raw, derived, start, end, frontier)
    manifest = {
        "run_id": run_id,
        "mode": "spend_only",
        "window": [start, end],
        "settled_through": frontier,
        "computed_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "run_dir": str(run),
        # Same resolution as fs.py / pull_ledger.py, which the pulls inherit (SCA-6184).
        "firestore_database": firestore_database(),
        "gcp_bytes_billed": (
            json.load(open(raw / "_gcp_pull_stats.json")).get("bytes_billed_total")
            if (raw / "_gcp_pull_stats.json").exists()
            else None
        ),
        "wall_seconds": round(time.time() - t0, 1),
    }
    (run / "run_manifest.json").write_text(json.dumps(manifest, indent=1))
    loaded = None
    if a.load:
        p = subprocess.run(
            [
                sys.executable,
                str(HERE / "load_bigquery.py"),
                "--derived",
                str(derived),
                "--raw",
                str(raw),
                "--run-id",
                run_id,
                "--settled-through",
                frontier,
                "--spend-only",
            ],
            capture_output=True,
            text=True,
        )
        sys.stderr.write(p.stderr)
        if p.returncode != 0:
            raise SystemExit("BigQuery load failed")
        loaded = json.loads(p.stdout)
        manifest["bigquery"] = loaded
        (run / "run_manifest.json").write_text(json.dumps(manifest, indent=1))
    if loaded is not None:
        # The loader re-prices the Mercury lines with the run rates it just loaded; print those rows.
        from assemble_spend_daily import read

        rates = read(derived, "mercury_run_rates.json")
        if rates is not None and artifact["modelled_window"]:
            window = artifact["modelled_window"]
            artifact = assemble_spend(raw, derived, min(window), max(window), artifact["frontier"], mercury_rates=rates)
    by_day = {}
    for r in artifact["rows"]:
        d = by_day.setdefault(r["date"], [0.0, 0.0, 0.0])
        d[0] += r["usd"] if r["in_margin_basis"] else 0.0
        d[1] += r["usd"] if r["in_all_in"] else 0.0
        d[2] += r["usd"] if r["basis_class"] == "memo" else 0.0  # a cross-check is never cost
    print("Omi spend ledger %s..%s  (run %s)  %s" % (start, end, run_id, "LOADED" if loaded else "not loaded"))
    for day in daterange(start, end):
        if day in by_day:
            v, al, memo = by_day[day]
            print("  %s variable $%-9.2f all-in $%-9.2f memo $%.2f" % (day, v, al, memo))
    print("  run dir: %s" % run)


if __name__ == "__main__":
    main()
