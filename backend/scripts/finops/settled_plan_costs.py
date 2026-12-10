"""Allocate the settled ledger's dollars using the existing plan cost drivers."""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

VARIABLE_COMPONENT = "ledger_variable_total"
ALL_IN_COMPONENT = "ledger_all_in_total"
UNATTRIBUTED = "unattributed"
# assemble_unit_cost.SYSTEM_SEGMENT: ledger rows with no owning user. They keep their measured
# drivers (LLM, audio) but are not a head, so headcount-split lines never land on them.
SYSTEM = "system"
MAX_DATES = 7
MAX_BYTES = 200 * 1024 * 1024
DRIVERS = {
    "llm_openai": "llm_openai_measured",
    "gcp_vertex_ai": "llm_gemini_list_memo",
    "gcp_gemini_api": "llm_gemini_list_memo",
    "gcp:compute:usage": "audio_pipeline_gcp",
    "stt_soniox": "audio_pipeline_gcp",
    "stt_deepgram": "audio_pipeline_gcp",
    "stt_modulate_run_rate": "audio_pipeline_gcp",
    "stripe_fees_subscription": "revenue",
}


def check_date_bound(dates: list[str]) -> None:
    if not 0 < len(dates) <= MAX_DATES or len(set(dates)) != len(dates):
        raise ValueError("settled plan allocation needs one to seven distinct UTC dates")


def plan_dates(rows: list[dict]) -> list[str]:
    return sorted({row["date"] for row in rows if row["segment_type"] == "plan" and row["inputs_settled"]})


def settlement_query(project: str, dataset: str, dates: list[str]) -> str:
    """Select one warehouse snapshot and fingerprint the accounting inputs used for allocation."""
    check_date_bound(dates)
    scope = ", ".join(f"DATE '{dt.date.fromisoformat(day).isoformat()}'" for day in dates)
    table = f"{project}.{dataset}"
    return f"""
WITH latest AS (
  SELECT date, source, line, status, basis_version, basis_class, usd, in_margin_basis, in_all_in
  FROM `{table}.spend_daily`
  WHERE date IN ({scope}) AND status != 'provisional'
  QUALIFY run_id = FIRST_VALUE(run_id) OVER (
    PARTITION BY date, source ORDER BY computed_at DESC, run_id DESC)
), book AS (
  SELECT date, plan, mrr_usd
  FROM `{table}.plan_revenue_daily`
  WHERE date IN ({scope})
  QUALIFY run_id = FIRST_VALUE(run_id) OVER (
    PARTITION BY date ORDER BY computed_at DESC, run_id DESC)
), revisions AS (
  SELECT date, TO_HEX(SHA256(TO_JSON_STRING(ARRAY_AGG(payload ORDER BY payload)))) AS revision
  FROM (
    SELECT date, TO_JSON_STRING(STRUCT('spend' AS kind, source, line, status, basis_version,
      basis_class, in_margin_basis, in_all_in, CAST(usd AS STRING) AS usd)) AS payload FROM latest
    UNION ALL
    SELECT date, TO_JSON_STRING(STRUCT('revenue' AS kind, plan,
      CAST(mrr_usd AS STRING) AS mrr_usd)) AS payload FROM book
  )
  GROUP BY date
), ledger_pools AS (
  SELECT date, ARRAY_AGG(STRUCT(line, CAST(usd AS STRING) AS usd, in_margin_basis, in_all_in)
                         ORDER BY line, source) AS pools
  FROM latest WHERE in_margin_basis OR in_all_in
  GROUP BY date
), plan_book AS (
  SELECT date, ARRAY_AGG(STRUCT(plan, CAST(mrr_usd AS STRING) AS mrr_usd) ORDER BY plan) AS book
  FROM book GROUP BY date
)
SELECT TO_JSON_STRING(STRUCT(
  FORMAT_DATE('%F', m.date) AS day, m.basis_version, revision,
  CAST(ROUND(CAST(m.variable_usd AS NUMERIC) * 100) AS INT64) AS variable_cents,
  CAST(ROUND(CAST(m.all_in_usd AS NUMERIC) * 100) AS INT64) AS all_in_cents,
  IFNULL(ledger_pools.pools, []) AS pools,
  plan_book.book AS book
)) AS settlement
FROM `{table}.margin_daily` AS m
JOIN revisions USING (date)
JOIN plan_book USING (date)
LEFT JOIN ledger_pools USING (date)
WHERE m.date IN ({scope}) AND m.current_basis AND m.complete
  AND m.variable_usd IS NOT NULL AND m.all_in_usd IS NOT NULL
  AND m.mrr_usd IS NOT NULL
"""


def cents(value: Decimal) -> int:
    return int((value * 100).to_integral_value(rounding=ROUND_HALF_UP))


def distribute(amount: int, weights: dict[str, Decimal]) -> dict[str, int]:
    eligible = {plan: weight for plan, weight in weights.items() if weight > 0}
    if not eligible:
        return {UNATTRIBUTED: amount}
    total = sum(eligible.values())
    magnitude = abs(amount)
    shares = {plan: magnitude * weight / total for plan, weight in eligible.items()}
    allocated = {plan: int(share) for plan, share in shares.items()}
    order = sorted(shares, key=lambda plan: (allocated[plan] - shares[plan], plan))
    for plan in order[: magnitude - sum(allocated.values())]:
        allocated[plan] += 1
    return {plan: (-value if amount < 0 else value) for plan, value in allocated.items()}


def allocate(rows: list[dict], settlement: dict, run_id: str, computed_at: str) -> list[dict]:
    by_component: dict[str, dict[str, Decimal]] = defaultdict(dict)
    users = {}
    for row in rows:
        plan, component = row["segment"], row["component"]
        if plan in by_component[component]:
            raise ValueError(f"duplicate settled plan input {plan}/{component}")
        by_component[component][plan] = Decimal(str(row["usd"] or 0))
        if component == "variable_total":
            users[plan] = row["users"]
    if not users:
        return []
    if any(set(by_component[driver]) != set(users) for driver in set(DRIVERS.values()) - {"revenue"}):
        raise ValueError("incomplete settled plan driver set")
    revenue = {row["plan"]: Decimal(row["mrr_usd"] or "0") for row in settlement["book"]}
    if len(revenue) != len(settlement["book"]):
        raise ValueError("duplicate settled plan revenue")
    headcount = {plan: Decimal(count) for plan, count in users.items() if plan != SYSTEM}
    by_component["revenue"] = revenue
    variable: dict[str, int] = defaultdict(int)
    all_in: dict[str, int] = defaultdict(int)
    ledger_totals: dict[str, Decimal] = defaultdict(Decimal)
    for pool in settlement["pools"]:
        usd = Decimal(pool["usd"])
        if pool["in_margin_basis"]:
            ledger_totals["variable_cents"] += usd
        if pool["in_all_in"]:
            ledger_totals["all_in_cents"] += usd
        driver = DRIVERS.get(pool["line"])
        weights = by_component[driver] if driver else headcount
        for plan, amount in distribute(cents(usd), weights).items():
            if pool["in_margin_basis"]:
                variable[plan] += amount
            if pool["in_all_in"]:
                all_in[plan] += amount
    for totals, target in ((variable, "variable_cents"), (all_in, "all_in_cents")):
        if abs(cents(ledger_totals[target]) - int(settlement[target])) > 1:
            raise ValueError(f"settled spend lines do not match {target}")
        residual = int(settlement[target]) - sum(totals.values())
        if residual:
            for plan, amount in distribute(residual, headcount).items():
                totals[plan] += amount
        if sum(totals.values()) != int(settlement[target]):
            raise ValueError(f"settled plan cents do not match {target}")

    segments = sorted(set(users) | set(revenue) | set(variable) | set(all_in) | {UNATTRIBUTED})
    return [
        {
            "date": settlement["day"],
            "segment_type": "plan",
            "segment": plan,
            "component": component,
            "method": "ledger-allocated",
            "usd": totals[plan] / 100,
            "users": users.get(plan, 0),
            "usd_per_user_day": totals[plan] / (100 * users[plan]) if users.get(plan) else None,
            "run_id": run_id,
            "computed_at": computed_at,
            "inputs_settled": True,
            "basis_version": settlement["basis_version"],
            "settlement_revision": settlement["revision"],
        }
        for plan in segments
        for component, totals in ((VARIABLE_COMPONENT, variable), (ALL_IN_COMPONENT, all_in))
    ]


def load_allocations(bq, project, dataset, rows, run_id, computed_at):
    by_day = defaultdict(list)
    for row in rows:
        if row["segment_type"] == "plan" and row["inputs_settled"]:
            if row["run_id"] != run_id:
                raise ValueError("plan weights must belong to the settled unit-cost run")
            by_day[row["date"]].append(row)
    if not by_day:
        return []
    sql = settlement_query(project, dataset, sorted(by_day))
    results = json.loads(
        bq(
            [
                "query",
                "--use_legacy_sql=false",
                "--format=json",
                f"--maximum_bytes_billed={MAX_BYTES}",
                "--job_timeout_ms=30000",
            ],
            stdin=sql,
            timeout=40,
        )
    )
    settlements = [json.loads(row["settlement"]) for row in results]
    if len({s["day"] for s in settlements}) != len(settlements):
        raise ValueError("duplicate settled ledger date")
    return [
        row
        for settlement in settlements
        for row in allocate(by_day[settlement["day"]], settlement, run_id, computed_at)
    ]
