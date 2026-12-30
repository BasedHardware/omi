#!/usr/bin/env python3
"""Cloud Run Job entrypoint for the daily Omi unit-cost producer.

Contract (matches the laptop cron shim, minus laptop-only paths):

  * date    = today (UTC) - 2, the GCP billing-export settlement frontier (D-2).
             A daily run also reloads up to GAP_FILL_CAP missing settled days in the
             trailing LOOKBACK_DAYS window, so one failed day does not stay a hole.
  * book    = a daily run first writes the frontier's Stripe plan book alone
             (run_unit_cost.py --book-only), so a later failure still leaves that
             day's plan_revenue_daily snapshot; its failure only warns.
  * FINOPS_DATE = YYYY-MM-DD loads that settled date only (one-off backfill).
  * FINOPS_BACKFILL_FROM = YYYY-MM-DD loads through the frontier, oldest first,
              at most 45 dates, with the same per-date leases. Mutually exclusive
              with FINOPS_DATE. Remove the env override after the one-off run.
  * FINOPS_SPEND_BACKFILL_FROM = YYYY-MM-DD reloads ONLY the spend ledger (spend_daily, its
              source tables and the margin_daily view) for that date through the frontier in
              one windowed run (run_unit_cost.py --spend-only): no users snapshot, gateway
              ledger, Firestore, unit-cost driver or plan-revenue MRR rows. It does refresh the
              four trial columns on existing plan_revenue_daily rows and re-pins the existing
              unit_cost_daily ledger plan allocations for the restated dates. Exclusive with the two above;
              at most SPEND_BACKFILL_CAP days. Remove the env override after the one-off run.
  * overlap = one producer run per date, globally. A GCS lease object
              (``gs://<FINOPS_LOCK_BUCKET>/locks/unit-cost/<date>.lock``) is created
              with a generation precondition; a second concurrent run loses the race
              verifies completion before skipping that date. An active lease
              without completed output returns nonzero so Cloud Run retries.
              A failed run releases its lease only after local and BigQuery writers stop.
  * auth    = ADC of the job's runtime service account (FINOPS_AUTH=cloudrun).
  * failure = non-zero exit so Cloud Run Job reports the execution as failed.
              Child pull stderr is copied onto this process's stderr (Cloud Logging).

Required runtime configuration:
  FINOPS_LOCK_BUCKET      GCS bucket for the daily overlap lease (name only, no secret).
  FINOPS_SECRETS_DIR      dir where Secret Manager volumes are mounted (default
                          /run/secrets/finops), containing the provider/prometheus/stripe
                          keys by file name (see cloudrun.SECRET_FILES).
Optional:
  FINOPS_WRITER_SA        expected runtime SA email (default finops-writer@based-hardware).
  FINOPS_RUN_ROOT         scratch dir for run artefacts (default /tmp/finops-runs).
"""

from __future__ import annotations

import ctypes
import datetime as dt
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import uuid

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bq_stub  # noqa: E402
import cloudrun  # noqa: E402
import finops_config  # noqa: E402

PRODUCER_TIMEOUT = 3600
SETTLEMENT_LAG_DAYS = 2
LOCK_TTL_HOURS = 6  # a crashed run's lease expires; content is just provenance metadata
LOOKBACK_DAYS = 14
GAP_FILL_CAP = 3
BACKFILL_CAP = 45
# A spend-only run reuses the daily pulls' fixed 90-day Mercury and Stripe windows ending at
# the frontier; Mercury lines need 30 posted days behind each date, so 60 days is the most
# one run can price completely.
SPEND_BACKFILL_CAP = 60
SPEND_BACKFILL_LEASE = "spend-backfill"
SERIES_START = dt.date(2026, 9, 1)


def lease_blob(date: str):
    from google.cloud import storage

    bucket_name = os.environ.get("FINOPS_LOCK_BUCKET", "").strip()
    if not bucket_name:
        raise SystemExit("FINOPS_LOCK_BUCKET is required for overlap protection")
    client = storage.Client(project=cloudrun.PROJECT)
    return client.bucket(bucket_name).blob("locks/unit-cost/%s.lock" % date)


def task_attempt() -> tuple[str, str, int] | None:
    execution = os.getenv("CLOUD_RUN_EXECUTION", "").strip()
    index = os.getenv("CLOUD_RUN_TASK_INDEX", "")
    attempt = os.getenv("CLOUD_RUN_TASK_ATTEMPT", "")
    if execution and index.isdecimal() and attempt.isdecimal():
        return execution, index, int(attempt)
    return None


def write_lease(blob, date: str, generation: int) -> int | None:
    """Only replace the generation we inspected. Keep the new generation for cleanup."""
    payload = {
        "date": date,
        "run_id": uuid.uuid4().hex[:12],
        "acquired_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "holder": cloudrun.runtime_identity(),
        "ttl_hours": LOCK_TTL_HOURS,
        "task_attempt": task_attempt(),
    }
    try:
        blob.upload_from_string(json.dumps(payload, indent=1), if_generation_match=generation)
        return blob.generation
    except Exception as e:  # noqa: BLE001
        if "412" in str(e) or "Precondition" in type(e).__name__:
            return None
        raise


def acquire_lease(date: str) -> int | None:
    return write_lease(lease_blob(date), date, 0)


def loader_stopped(date: str, generation: int) -> bool:
    try:
        if bq_stub.drain_loader(f"{date}.{generation}"):
            return True
    except Exception as error:  # noqa: BLE001
        sys.stderr.write("BigQuery cleanup failed for %s: %s\n" % (date, type(error).__name__))
    sys.stderr.write("retaining lease for %s until BigQuery completion is confirmed\n" % date)
    return False


def takeover_if_stale(date: str) -> int | None:
    blob = lease_blob(date)
    try:
        blob.reload()
    except Exception:  # noqa: BLE001
        return acquire_lease(date)
    age_h = (dt.datetime.now(dt.timezone.utc) - blob.updated).total_seconds() / 3600.0
    if age_h < LOCK_TTL_HOURS or not loader_stopped(date, blob.generation):
        return None
    return write_lease(blob, date, blob.generation)


def reclaim_previous_attempt(date: str) -> int | None:
    """A Cloud Run retry follows a failed attempt of this execution and task index."""
    current = task_attempt()
    if not current or current[2] == 0:
        return None
    blob = lease_blob(date)
    blob.reload()
    generation = blob.generation
    payload = json.loads(blob.download_as_text(if_generation_match=generation))
    execution, index, attempt = current
    if payload.get("task_attempt") != [execution, index, attempt - 1]:
        return None
    if not loader_stopped(date, generation):
        return None
    return write_lease(blob, date, generation)


def release_lease(date: str, generation: int) -> None:
    """Never delete a replacement owner's lease or abandon a live remote writer."""
    if not loader_stopped(date, generation):
        return
    try:
        lease_blob(date).delete(if_generation_match=generation)
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("lease release failed for %s: %s\n" % (date, type(e).__name__))


def settlement_frontier(today: dt.date) -> dt.date:
    return today - dt.timedelta(days=SETTLEMENT_LAG_DAYS)


def parse_explicit_date(raw: str, today: dt.date) -> str:
    """FINOPS_DATE must be a settled day inside the finops series. Never a future day."""
    try:
        day = dt.date.fromisoformat(raw.strip())
    except ValueError as e:
        raise SystemExit("FINOPS_DATE must be YYYY-MM-DD") from e
    frontier = settlement_frontier(today)
    if day > frontier:
        raise SystemExit("FINOPS_DATE %s is not settled (frontier %s)" % (day.isoformat(), frontier.isoformat()))
    if day < SERIES_START:
        raise SystemExit("FINOPS_DATE %s is before the finops series start" % day.isoformat())
    return day.isoformat()


def gap_fill_dates(
    today: dt.date,
    present: set[str],
    lookback: int = LOOKBACK_DAYS,
    cap: int = GAP_FILL_CAP,
) -> tuple[list[str], list[str]]:
    """Missing settled days before the frontier, oldest first, capped.

    The frontier itself is the primary daily load, not a gap. Returns
    (to_fill, skipped_over_cap).
    """
    frontier = settlement_frontier(today)
    start = max(SERIES_START, today - dt.timedelta(days=lookback))
    missing: list[str] = []
    day = start
    while day < frontier:
        iso = day.isoformat()
        if iso not in present:
            missing.append(iso)
        day += dt.timedelta(days=1)
    return missing[:cap], missing[cap:]


def load_present_days(start: str, end: str) -> set[str] | None:
    """Days with a completed unit-cost total and billing spend from the same run, or from a
    spend-only backfill (which never writes unit cost). None means discovery failed."""
    try:
        from google.cloud import bigquery  # type: ignore[attr-defined]
    except ImportError:
        sys.stderr.write("gap-fill discovery unavailable (no bigquery client); loading frontier only\n")
        return None
    try:
        client = bigquery.Client(project=cloudrun.PROJECT)
        sql = """
          SELECT DISTINCT FORMAT_DATE('%F', unit.date) AS day
          FROM `based-hardware.omi_finops.unit_cost_daily` AS unit
          JOIN `based-hardware.omi_finops.spend_daily` AS spend
            ON spend.date = unit.date
           AND (spend.run_id = unit.run_id OR STARTS_WITH(spend.run_id, 'spend-only_'))
          WHERE unit.date BETWEEN @start AND @end
            AND spend.date BETWEEN @start AND @end
            AND unit.segment_type = 'total' AND unit.component = 'fully_loaded'
            AND spend.source = 'billing_export' AND spend.inputs_settled
        """
        job = client.query(
            sql,
            job_config=bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("start", "DATE", dt.date.fromisoformat(start)),
                    bigquery.ScalarQueryParameter("end", "DATE", dt.date.fromisoformat(end)),
                ]
            ),
        )
        return {row.day for row in job.result()}
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("gap-fill discovery failed (%s); loading frontier only\n" % type(e).__name__)
        return None


def dates_for_run(today: dt.date, present: set[str] | None, explicit: str, backfill_from: str = "") -> list[str]:
    if backfill_from:
        if explicit:
            raise SystemExit("FINOPS_DATE and FINOPS_BACKFILL_FROM are mutually exclusive")
        start = dt.date.fromisoformat(parse_explicit_date(backfill_from, today))
        count = (settlement_frontier(today) - start).days + 1
        if count > BACKFILL_CAP:
            raise SystemExit("FINOPS_BACKFILL_FROM exceeds %d days; use bounded FINOPS_DATE runs" % BACKFILL_CAP)
        return [(start + dt.timedelta(days=i)).isoformat() for i in range(count)]
    if explicit:
        return [parse_explicit_date(explicit, today)]
    frontier = settlement_frontier(today).isoformat()
    if present is None:
        return [frontier]
    extras, skipped = gap_fill_dates(today, present)
    if skipped:
        sys.stderr.write("gap-fill cap skipped: %s\n" % ",".join(skipped))
    return extras + [frontier]


def ensure_config() -> dict | None:
    """Fetch the private GCS config bundle into FINOPS_RUN_ROOT/config.

    A preset FINOPS_CONFIG_DIR is a local/test override only; on Cloud Run
    (CLOUD_RUN_JOB set) the verified bundle is always fetched.
    """
    if os.environ.get("FINOPS_CONFIG_DIR", "").strip() and not os.environ.get("CLOUD_RUN_JOB", "").strip():
        return None
    run_root = pathlib.Path(os.environ.get("FINOPS_RUN_ROOT", "/tmp/finops-runs"))
    meta = finops_config.fetch_gcs_bundle(run_root / "config", project=cloudrun.PROJECT)
    sys.stderr.write("finops config loaded: sha256=%s kb_sha=%s\n" % (meta["config_sha256"][:12], meta["kb_sha"][:12]))
    return meta


def main() -> int:
    today = dt.datetime.now(dt.timezone.utc).date()
    identity = cloudrun.assert_runtime_identity()
    explicit = os.environ.get("FINOPS_DATE", "").strip()
    backfill_from = os.environ.get("FINOPS_BACKFILL_FROM", "").strip()
    spend_from = os.environ.get("FINOPS_SPEND_BACKFILL_FROM", "").strip()
    if spend_from:
        if explicit or backfill_from:
            raise SystemExit("FINOPS_SPEND_BACKFILL_FROM is exclusive with FINOPS_DATE and FINOPS_BACKFILL_FROM")
        os.environ.setdefault("FINOPS_RUN_ROOT", "/tmp/finops-runs")
        os.environ["FINOPS_AUTH"] = "cloudrun"
        ensure_config()
        start, end = spend_window(today, spend_from)
        sys.stderr.write("finops cloudrun producer: spend-only %s..%s runtime_sa=%s\n" % (start, end, identity))
        return run_spend_backfill(start, end)
    present = None
    if not explicit and not backfill_from:
        frontier = settlement_frontier(today)
        present = load_present_days(
            max(SERIES_START, today - dt.timedelta(days=LOOKBACK_DAYS)).isoformat(),
            frontier.isoformat(),
        )
    dates = dates_for_run(today, present, explicit, backfill_from)
    sys.stderr.write("finops cloudrun producer: dates=%s runtime_sa=%s\n" % (",".join(dates), identity))

    os.environ.setdefault("FINOPS_RUN_ROOT", "/tmp/finops-runs")
    os.environ["FINOPS_AUTH"] = "cloudrun"
    ensure_config()

    if not explicit and not backfill_from:
        snapshot_book(settlement_frontier(today).isoformat())

    failed = []
    for date in dates:
        if run_one(date) != 0:
            failed.append(date)
            break  # fail fast; Cloud Run retry resumes from the first unsuccessful lease
    if failed:
        sys.stderr.write("FINOPS FAILED dates: %s\n" % ",".join(failed))
        return 1
    return 0


def spend_window(today: dt.date, raw: str) -> tuple[str, str]:
    start = dt.date.fromisoformat(parse_explicit_date(raw, today))
    end = settlement_frontier(today)
    if (end - start).days + 1 > SPEND_BACKFILL_CAP:
        raise SystemExit("FINOPS_SPEND_BACKFILL_FROM exceeds %d days" % SPEND_BACKFILL_CAP)
    return start.isoformat(), end.isoformat()


def run_spend_backfill(start: str, end: str) -> int:
    generation = acquire_lease(SPEND_BACKFILL_LEASE) or takeover_if_stale(SPEND_BACKFILL_LEASE)
    if not generation:
        sys.stderr.write("another spend backfill owns the lease; retry required\n")
        return 1
    try:
        return subprocess_run(end, backfill_from=start, spend_only=True, lease=f"{SPEND_BACKFILL_LEASE}.{generation}")
    finally:
        release_lease(SPEND_BACKFILL_LEASE, generation)


def snapshot_book(frontier: str) -> None:
    """Today's Stripe book first: Stripe is not replayable, so a day whose later steps fail
    would otherwise have no snapshot. Only a confirmed stopped writer can be skipped."""
    if subprocess_run(frontier, book_only=True, lease=f"book-{frontier}") != 0:
        sys.stderr.write("WARNING: plan book snapshot failed for %s; the full run still loads it\n" % frontier)


def run_one(date: str) -> int:
    generation = acquire_lease(date) or takeover_if_stale(date)
    if not generation:
        present = load_present_days(date, date)
        if present is not None and date in present:
            sys.stderr.write("already completed %s; skipping (matching settled spend run)\n" % date)
            return 0
        generation = reclaim_previous_attempt(date)
        if not generation:
            sys.stderr.write("another run owns %s; completion unverified, retry required\n" % date)
            return 1
        sys.stderr.write("reclaimed previous attempt's lease for %s\n" % date)
    try:
        rc = subprocess_run(date, lease=f"{date}.{generation}")
    except subprocess.TimeoutExpired:
        release_lease(date, generation)
        raise
    if rc != 0:
        release_lease(date, generation)
    return rc


def _kill_and_reap(producer: subprocess.Popen) -> None:
    # The leader may have exited while a loader is still writing.
    try:
        os.killpg(producer.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    producer.wait()
    while True:
        try:
            os.waitpid(-producer.pid, 0)
        except ChildProcessError:
            # Outside Linux, init reaps orphans. Wait until the group is gone.
            try:
                os.killpg(producer.pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.01)


def _run_producer(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    # Cloud Run is Linux. Adopt orphaned loaders even when we are not container PID 1.
    if sys.platform == "linux" and os.getpid() != 1:
        pr_set_child_subreaper = 36
        if ctypes.CDLL(None, use_errno=True).prctl(pr_set_child_subreaper, 1, 0, 0, 0) != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))

    # Inherited pipes would keep communicate() waiting after a failed leader exits.
    with tempfile.TemporaryFile(mode="w+") as stdout, tempfile.TemporaryFile(mode="w+") as stderr:
        with subprocess.Popen(argv, stdout=stdout, stderr=stderr, env=env, start_new_session=True) as producer:
            try:
                rc = producer.wait(timeout=PRODUCER_TIMEOUT)
            except subprocess.TimeoutExpired:
                _kill_and_reap(producer)
                raise
            if rc != 0:
                _kill_and_reap(producer)
            stdout.seek(0)
            stderr.seek(0)
            return subprocess.CompletedProcess(argv, rc, stdout.read(), stderr.read())


def subprocess_run(
    date: str, backfill_from: str = "", spend_only: bool = False, book_only: bool = False, lease: str = ""
) -> int:
    entry = HERE / "run_unit_cost.py"
    env = dict(os.environ)
    env["FINOPS_AUTH"] = "cloudrun"
    env["FINOPS_PRODUCER_LEASE"] = lease
    argv = [sys.executable, str(entry), "--date", date, "--load"]
    if backfill_from:
        argv += ["--backfill-from", backfill_from]
    if spend_only:
        argv.append("--spend-only")
    if book_only:
        argv.append("--book-only")
        env["FINOPS_BOOK_OWNER"] = uuid.uuid4().hex
    # A previous attempt may have died before cleanup. Never start another book
    # or full load over a pending snapshot, including on explicit date retries.
    if lease and not spend_only and not bq_stub.drain_loader(f"book-{date}", cancel=False):
        if book_only:
            raise RuntimeError(f"previous plan book job still active for {date}")
        sys.stderr.write(f"plan book job still active for {date}; retry required\n")
        return 1

    def stop_book_writer() -> None:
        if book_only and not bq_stub.drain_loader(lease, owner=env["FINOPS_BOOK_OWNER"]):
            raise RuntimeError(f"plan book job still active for {date}")

    try:
        p = _run_producer(argv, env=env)
    except subprocess.TimeoutExpired:
        stop_book_writer()
        raise
    if p.returncode != 0:
        stop_book_writer()
        sys.stderr.write("FINOPS FAILED for %s (rc=%d)\n" % (date, p.returncode))
        tail = [line for line in (p.stderr or "").strip().splitlines() if line.strip()][-80:]
        sys.stderr.write("\n".join(tail) + "\n")
        if p.stdout and p.stdout.strip():
            sys.stderr.write("stdout tail:\n%s\n" % "\n".join(p.stdout.strip().splitlines()[-20:]))
        return p.returncode
    # Successful child warnings would otherwise disappear before Cloud Logging.
    for line in (p.stderr or "").splitlines():
        if line.startswith("WARNING:"):
            sys.stderr.write(line + "\n")
    if (p.stdout or "").strip():
        sys.stdout.write(p.stdout.strip() + "\n")
    return 0


if __name__ == "__main__":
    # Preflight subcommands used by the deploy workflow's image smoke:
    #   (no args) = normal daily production run
    #   identity  = assert the runtime SA and print it (used with ADC present)
    #   --help    = usage only
    if len(sys.argv) > 1:
        arg = sys.argv[1]
        if arg in ("-h", "--help"):
            print(__doc__)
            sys.exit(0)
        if arg == "identity":
            sys.exit(0 if cloudrun.assert_runtime_identity() else 1)
        raise SystemExit("usage: cloudrun_entry.py [--help | identity]")
    sys.exit(main())
