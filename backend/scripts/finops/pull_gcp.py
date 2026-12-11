#!/usr/bin/env python3
"""Pull the GCP billing export for a usage-day window, classified into cost components.

Reads the active GCP billing export table configured via ``FINOPS_GCP_BILLING_TABLE``
or ``FINOPS_CONFIG_DIR/gcp_billing.json`` under the read-only bot. Five artefacts,
all in the run's raw/ dir:

  gcp_components_daily.json   day x component x platform_structural, gross/credits/net
  gcp_day_resource_top.json   top-3000 (day, service, sku, resource) rows, with labels
  gcp_day_service_sku.json    day x project x service x sku x is_one_time (dev split, spend ledger)
  gcp_recon.json              window totals straight off the export, for reconciliation
  gcp_day_margin_class.json   day x variable/fixed margin class x is_one_time (spend allocation input)

Rules that are load-bearing and easy to get wrong:
  * the table is partitioned on _PARTITIONTIME; filter it AND usage_start_time or the scan
    is unbounded. _PARTITIONTIME is set two days wide of the usage window because a usage
    day keeps landing in later partitions until it settles (D-2).
  * net = cost + credits. Never report gross.
  * never sum any predecessor billing account export table into finops totals.
  * Firestore bills under service.description='App Engine'; it is matched by SKU only.
  * every query runs with --maximum_bytes_billed so a classifier mistake cannot bill a scan.
  * one_time_events.json is evaluated by every artefact that classifies a row: the component
    classifier (as leading CASE branches) and the spend ledger's two inputs (as is_one_time),
    so a dated one-off never lands in a run-rate or margin line in one view but not another.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import finops_config  # noqa: E402

AUTH_MODE = os.environ.get("FINOPS_AUTH", "local")  # 'local' (laptop cron) | 'cloudrun'
if AUTH_MODE == "cloudrun":
    import cloudrun  # noqa: E402

    assert_readonly_identity = cloudrun.assert_runtime_identity
    PROJECT = cloudrun.PROJECT
    READONLY_ENV = None  # no env script in Cloud Run; bq runs through bq_stub
else:
    from gcpauth import READONLY_ENV, assert_readonly_identity, PROJECT  # noqa: E402

MAX_BYTES = 2147483648  # 2 GiB ceiling per query
# A long backfill window scans proportionally more partitions; the guard scales with the
# window (still a hard ceiling, about $0.02 per extra GiB) instead of failing the backfill.
MAX_BYTES_PER_DAY = 64 * 1024 * 1024


# The margin usage classifier (SCA-5490 / SCA-6832). A row is variable only when it is a
# usage SKU of a demand-driven service: Firestore read/write/delete ops, GCS Class A/B ops,
# the four request-serving Cloud Run services (backend, backend-integration, backend-sync,
# desktop-backend), and CPU/RAM of the audio GKE node pools.
# The retired backend-projection-pump is out of the list (Cloud Run deletion 2026-12-11,
# SCA-8585); days it still had billed Cloud Run rows classify as fixed on a rerun.
# The private KB margin basis (2026-11-28.1) names the same request-serving services in its GCP
# usage SKU rule and split.line_classes; the ledger method version is unchanged because the
# method is the same and only the service list was corrected (David 2026-12-05).
MARGIN_CLASS_SQL = """
SELECT DATE(usage_start_time) AS usage_day,
       IF(project.id = 'based-hardware', 'prod', 'dev') AS project_class,
       service.description AS service,
       CASE WHEN service.description IN ('App Engine', 'Cloud Firestore') THEN 'firestore'
            WHEN service.description = 'Cloud Storage' THEN 'gcs'
            WHEN service.description = 'Cloud Run' THEN 'cloud_run'
            WHEN service.description IN ('Compute Engine', 'Kubernetes Engine') THEN 'compute'
            ELSE 'other' END AS margin_group,
       CASE WHEN service.description IN ('App Engine', 'Cloud Firestore')
              THEN REGEXP_CONTAINS(sku.description, r'Read Ops|Entity Writes|Entity Deletes')
            WHEN service.description = 'Cloud Storage'
              THEN REGEXP_CONTAINS(sku.description, r'Class A Operations|Class B Operations')
            WHEN service.description = 'Cloud Run'
              THEN IFNULL(resource.name, '') IN ('backend', 'backend-integration', 'backend-sync', 'desktop-backend')
            WHEN service.description IN ('Compute Engine', 'Kubernetes Engine')
              THEN REGEXP_CONTAINS(IFNULL((SELECT l.value FROM UNNEST(labels) l
                                           WHERE l.key = 'goog-k8s-node-pool-name' LIMIT 1), ''),
                                   r'^(batch-pipeline|parakeet|nllb|engine-|diarizer|vad-|backend-listen|pusher)')
                   AND REGEXP_CONTAINS(sku.description, r'(?i)core|ram')
                   AND NOT REGEXP_CONTAINS(sku.description, r'(?i)nvidia|gpu')
            ELSE FALSE END AS usage_variable,
       {one_time} AS is_one_time,
       ROUND(SUM({net}), 6) AS net
FROM `{table}`
{where}
GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY 1, 2, 3, 4, 5, 6
"""

SERVICE_SKU_SQL = """
SELECT DATE(usage_start_time) AS usage_day, project.id AS project_id,
       service.description AS service, sku.description AS sku,
       {one_time} AS is_one_time,
       SUM(usage.amount) AS usage_amount, ANY_VALUE(usage.unit) AS usage_unit,
       ROUND(SUM(cost),6) AS gross,
       ROUND(SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c),0)),6) AS credits,
       ROUND(SUM({net}),6) AS net
FROM `{table}`
{where}
GROUP BY 1,2,3,4,5 ORDER BY usage_day, net DESC
"""


def one_time_events(events_path: pathlib.Path) -> list[dict]:
    if not events_path.exists():
        return []
    return json.load(open(events_path)).get("events", [])


def _one_time_conditions(e: dict) -> list[str]:
    conds = ["DATE(usage_start_time) BETWEEN '%s' AND '%s'" % (e["date_from"], e["date_to"])]
    if e.get("sku_like"):
        conds.append("sku.description LIKE '%s'" % e["sku_like"])
    if e.get("resource_like"):
        conds.append("IFNULL(resource.global_name, resource.name) LIKE '%s'" % e["resource_like"])
    if e.get("service"):
        conds.append("service.description = '%s'" % e["service"])
    return conds


def one_time_case(events_path: pathlib.Path) -> str:
    """Render the dated one-off rules as leading CASE branches."""
    out = [
        "  WHEN %s\n       THEN '%s'" % ("\n       AND ".join(_one_time_conditions(e)), e["component"])
        for e in one_time_events(events_path)
    ]
    return "\n".join(out) if out else "  -- (no one-time rules registered)"


def one_time_predicate(events_path: pathlib.Path) -> str:
    """The same dated one-off rules as one boolean: TRUE where one_time_case would match.

    The spend ledger's inputs carry it as is_one_time so a matched prod row leaves its
    variable or fixed line for the gcp_one_time memo, exactly as the classifier keeps it
    out of every allocation pool.
    """
    rules = ["(%s)" % " AND ".join(_one_time_conditions(e)) for e in one_time_events(events_path)]
    return "(%s)" % "\n         OR ".join(rules) if rules else "FALSE"


def service_sku_sql(table: str, where: str, net: str, events_path: pathlib.Path) -> str:
    return SERVICE_SKU_SQL.format(table=table, where=where, net=net, one_time=one_time_predicate(events_path))


def margin_class_sql(table: str, where: str, net: str, events_path: pathlib.Path) -> str:
    return MARGIN_CLASS_SQL.format(table=table, where=where, net=net, one_time=one_time_predicate(events_path))


def classifier(events_path: pathlib.Path) -> str:
    sql = (HERE / "gcp_component_classifier.sql").read_text()
    # the file documents both the component CASE and the platform CASE; take the first only
    case_sql = sql[sql.index("CASE") : sql.index("END AS component,") + len("END AS component,")]
    case_sql = case_sql.replace("{{ONE_TIME_RULES}}", one_time_case(events_path))
    return case_sql[: -len(" AS component,")]  # bare CASE ... END


WINDOW_DAYS = 1
SPEND_ONLY = False
# Artefacts only the unit-cost allocation reads; a spend-only backfill never scans for them.
ALLOCATION_ONLY = {"components", "resource_top", "recon"}


def max_bytes() -> int:
    return max(MAX_BYTES, (WINDOW_DAYS + 5) * MAX_BYTES_PER_DAY)


def bq(sql: str, out: pathlib.Path, label: str, max_rows: int = 100000) -> dict:
    if SPEND_ONLY and label in ALLOCATION_ONLY:
        sys.stderr.write("  %-22s skipped (spend-only)\n" % label)
        return {"skipped": True}
    job_id = "finops_%s_%d" % (label, int(dt.datetime.now().timestamp()))
    if AUTH_MODE == "cloudrun":
        stub = HERE / "bq_stub.py"
        cmd = [
            sys.executable,
            str(stub),
            "query",
            "--project_id=%s" % PROJECT,
            "--job_id=%s" % job_id,
            "--maximum_bytes_billed=%d" % max_bytes(),
            "--use_legacy_sql=false",
            "--format=json",
            "--max_rows=%d" % max_rows,
        ]
        p = subprocess.run(cmd, input=sql, capture_output=True, text=True, timeout=1800)
        if p.returncode != 0:
            raise SystemExit("bq query %s failed:\n%s" % (label, p.stderr[-2000:]))
        out.write_text(p.stdout)
        billed = None
        n = len(json.loads(p.stdout or "[]"))
        sys.stderr.write("  %-22s rows=%-6d billed=%s bytes  -> %s\n" % (label, n, billed, out.name))
        return {"job_id": job_id, "rows": n, "bytes_billed": billed}
    cmd = (
        'source "%s" >/dev/null 2>&1; '
        "bq query --project_id=%s --job_id=%s --maximum_bytes_billed=%d "
        "--use_legacy_sql=false --format=json --max_rows=%d" % (READONLY_ENV, PROJECT, job_id, max_bytes(), max_rows)
    )
    p = subprocess.run(["bash", "-lc", cmd], input=sql, capture_output=True, text=True, timeout=1800)
    if p.returncode != 0:
        raise SystemExit("bq query %s failed:\n%s" % (label, p.stderr[-2000:]))
    out.write_text(p.stdout)
    stats = subprocess.run(
        [
            "bash",
            "-lc",
            'source "%s" >/dev/null 2>&1; bq --project_id=%s --format=json show -j %s'
            % (READONLY_ENV, PROJECT, job_id),
        ],
        capture_output=True,
        text=True,
        timeout=300,
    )
    billed = None
    try:
        billed = int(json.loads(stats.stdout)["statistics"]["query"]["totalBytesBilled"])
    except Exception:
        pass
    n = len(json.loads(p.stdout or "[]"))
    sys.stderr.write("  %-22s rows=%-6d billed=%s bytes  -> %s\n" % (label, n, billed, out.name))
    return {"job_id": job_id, "rows": n, "bytes_billed": billed}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True, help="first usage day, inclusive (YYYY-MM-DD)")
    ap.add_argument("--end", required=True, help="last usage day, inclusive (YYYY-MM-DD)")
    ap.add_argument("--raw", required=True)
    ap.add_argument(
        "--spend-only",
        action="store_true",
        help="only the artefacts the spend ledger reads (service/SKU and the margin usage split)",
    )
    a = ap.parse_args()
    global WINDOW_DAYS, SPEND_ONLY
    SPEND_ONLY = a.spend_only
    WINDOW_DAYS = (dt.date.fromisoformat(a.end) - dt.date.fromisoformat(a.start)).days + 1

    assert_readonly_identity()
    raw = pathlib.Path(a.raw)
    raw.mkdir(parents=True, exist_ok=True)
    end_excl = (dt.date.fromisoformat(a.end) + dt.timedelta(days=1)).isoformat()
    # a usage day keeps arriving in later partitions; open the partition filter two days each way
    p_lo = (dt.date.fromisoformat(a.start) - dt.timedelta(days=2)).isoformat()
    p_hi = (dt.date.fromisoformat(a.end) + dt.timedelta(days=3)).isoformat()
    where = (
        "WHERE _PARTITIONTIME >= TIMESTAMP('%s') AND _PARTITIONTIME < TIMESTAMP('%s')\n"
        "  AND usage_start_time >= TIMESTAMP('%s') AND usage_start_time < TIMESTAMP('%s')"
        % (p_lo, p_hi, a.start, end_excl)
    )
    table = finops_config.checked_billing_export_table()
    events_path = finops_config.resolve("one_time_events.json")
    case_sql = classifier(events_path)
    net = "cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c),0)"

    stats = {}
    stats["components"] = bq(
        f"""
WITH base AS (
  SELECT DATE(usage_start_time) AS usage_day,
         {case_sql} AS component,
         usage.amount AS usage_amount,
         cost AS gross,
         IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c),0) AS credits
  FROM `{table}`
  {where}
)
SELECT usage_day, component,
  CASE
    WHEN STARTS_WITH(component, 'one_time')                      THEN 'one_time'
    WHEN component = 'vertex_pt_reservation'                     THEN 'fixed'
    WHEN component IN ('embeddings','cloud_run_desktop_backend') THEN 'desktop'
    WHEN component IN ('asr_gpu_fleet','storage_audio')          THEN 'mobile'
    WHEN component = 'bigquery'                                  THEN 'overhead'
    ELSE 'shared'
  END AS platform_structural,
  ROUND(SUM(gross),6) AS gross, ROUND(SUM(credits),6) AS credits,
  ROUND(SUM(gross+credits),6) AS net, SUM(usage_amount) AS usage_amount
FROM base GROUP BY 1,2,3 ORDER BY usage_day, net DESC
""",
        raw / "gcp_components_daily.json",
        "components",
    )

    stats["resource_top"] = bq(
        f"""
SELECT DATE(usage_start_time) AS usage_day, project.id AS project_id,
       service.description AS service, sku.description AS sku,
       resource.global_name AS resource_global_name, resource.name AS resource_name,
       ANY_VALUE(TO_JSON_STRING(labels)) AS labels,
       ANY_VALUE(TO_JSON_STRING(system_labels)) AS system_labels,
       SUM(usage.amount) AS usage_amount, ANY_VALUE(usage.unit) AS usage_unit,
       ROUND(SUM(cost),6) AS gross,
       ROUND(SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c),0)),6) AS credits,
       ROUND(SUM({net}),6) AS net
FROM `{table}`
{where}
GROUP BY 1,2,3,4,5,6 ORDER BY gross DESC LIMIT 3000
""",
        raw / "gcp_day_resource_top.json",
        "resource_top",
        max_rows=3000,
    )

    stats["service_sku"] = bq(
        service_sku_sql(table, where, net, events_path),
        raw / "gcp_day_service_sku.json",
        "service_sku",
    )

    # Margin usage split (SCA-5490, basis 2026-11-28.1): the usage SKUs of the services that
    # carry both fixed and variable cost. Same rule as the margin producer's GCP_VAR_SQL;
    # GPU SKUs stay fixed (the busy share is not in billing). is_one_time flags the same
    # rows the component classifier sends to one_time_*; the ledger moves prod ones to memo.
    stats["margin_class"] = bq(
        margin_class_sql(table, where, net, events_path),
        raw / "gcp_day_margin_class.json",
        "margin_class",
    )

    stats["recon"] = bq(
        f"""
SELECT DATE(usage_start_time) AS usage_day,
       ROUND(SUM(cost),6) AS gross,
       ROUND(SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c),0)),6) AS credits,
       ROUND(SUM({net}),6) AS net, COUNT(*) AS rows_n,
       MAX(usage_end_time) AS max_usage_end_time
FROM `{table}`
{where}
GROUP BY 1 ORDER BY 1
""",
        raw / "gcp_recon.json",
        "recon",
    )

    (raw / "_gcp_pull_stats.json").write_text(
        json.dumps(
            {
                "window": [a.start, a.end],
                "table": table,
                "queries": stats,
                "bytes_billed_total": sum(v.get("bytes_billed") or 0 for v in stats.values()),
            },
            indent=1,
        )
    )
    tot = sum(v.get("bytes_billed") or 0 for v in stats.values())
    sys.stderr.write("GCP pull done: %.2f GiB billed (~$%.4f)\n" % (tot / 2**30, tot / 2**40 * 6.25))


if __name__ == "__main__":
    main()
