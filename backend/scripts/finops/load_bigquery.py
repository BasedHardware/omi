#!/usr/bin/env python3
"""Load an assembled run into `based-hardware.omi_finops`.

Writes run as finops-writer@based-hardware (verified by name first); every read in the
pipeline runs as the read-only bot. Loads are IDEMPOTENT per date: rows for the dates in
this run are deleted and re-inserted inside one BigQuery transaction, so re-running a date
replaces it rather than doubling it.

Tables (all partitioned by `date`, no partition expiry):
  unit_cost_daily          long format: date x segment_type x segment x component x method
  unit_cost_reconciliation what each pool cost vs what landed on user-days
  plan_revenue_daily       Stripe snapshot, carrying snapshot_date so it stays honest
  unit_cost_user_day       per (date, uid_hash) allocation. HASHED uids only, never raw.
  mercury_*                vendor-spend aggregates (load_mercury; dark when Mercury is off)
  stripe_fee_daily         measured Stripe processing fees (dark while the fee scope is missing)
  vendor_balance_snapshot  Soniox prepaid-balance snapshots (dark while the org key is off)
  vendor_balance_spend_daily  daily spend derived from consecutive snapshots
  stt_modulate_modelled_daily modelled Modulate STT cost (Prometheus seconds x committed price)
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack, contextmanager
import csv
import datetime as dt
from decimal import Decimal, InvalidOperation
import json
import math
import os
import pathlib
import subprocess
import sys
import tempfile
import uuid

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from assemble_spend_daily import assemble, read  # noqa: E402
from assemble_unit_cost import COMPS  # noqa: E402
import load_mercury  # noqa: E402
import pull_vendor_balance  # noqa: E402
from pull_stripe import RECOGNITION_FROM  # noqa: E402
from settled_plan_costs import (  # noqa: E402
    ALL_IN_COMPONENT,
    MAX_BYTES,
    MAX_DATES,
    VARIABLE_COMPONENT,
    allocate,
    check_date_bound,
    load_allocations,
    plan_dates,
    settlement_query,
)

AUTH_MODE = os.environ.get("FINOPS_AUTH", "local")  # 'local' (laptop cron) | 'cloudrun'
if AUTH_MODE == "cloudrun":
    import cloudrun  # noqa: E402

    PROJECT = cloudrun.PROJECT
    assert_writer_identity = cloudrun.assert_runtime_identity
else:
    from gcpauth import PROJECT, assert_writer_identity  # noqa: E402

DATASET = "omi_finops"
LOCATION = "US"  # same location as gcp_billing_export, so the two can be joined

SCHEMAS = {
    "unit_cost_daily": [
        ("date", "DATE"),
        ("segment_type", "STRING"),
        ("segment", "STRING"),
        ("component", "STRING"),
        ("method", "STRING"),
        ("usd", "FLOAT64"),
        ("users", "INT64"),
        ("usd_per_user_day", "FLOAT64"),
        ("run_id", "STRING"),
        ("computed_at", "TIMESTAMP"),
        ("inputs_settled", "BOOL"),
        ("basis_version", "STRING"),
        ("settlement_revision", "STRING"),
    ],
    "unit_cost_reconciliation": [
        ("date", "DATE"),
        ("pool", "STRING"),
        ("pool_usd", "FLOAT64"),
        ("allocated_usd", "FLOAT64"),
        ("delta_pct", "FLOAT64"),
        ("invoice_source", "STRING"),
        ("note", "STRING"),
        ("run_id", "STRING"),
        ("computed_at", "TIMESTAMP"),
        ("inputs_settled", "BOOL"),
    ],
    "plan_revenue_daily": [
        ("date", "DATE"),
        ("plan", "STRING"),
        ("paying_subs", "INT64"),
        ("trialing_subs", "INT64"),
        ("mrr_usd", "FLOAT64"),
        ("arpu_usd", "FLOAT64"),
        ("snapshot_date", "DATE"),
        ("run_id", "STRING"),
        ("computed_at", "TIMESTAMP"),
        # Added 2026-10-22 (nullable; `ensure_table` reconciles the live table before the load).
        # Book-wide distinct counts repeated on every plan row of a snapshot.
        ("paying_customers", "INT64"),
        ("non_usd_paying_subs", "INT64"),
        # Added 2026-12-06 Option A (nullable; book-wide daily <=31d trial conversion & credit,
        # NULL before 2026-11-08; repeated per day on plan_revenue_daily so existing TV reader
        # table grants cover margin_daily without new IAM).
        ("standard_trialing_subs", "INT64"),
        ("long_trialing_subs", "INT64"),
        ("trial_conversion_rate", "FLOAT64"),
        ("trial_credit_usd_day", "FLOAT64"),
        # Added 2026-12-18, profit basis 2026-12-18.1 (David Zhang 2026-12-18; nullable, NULL before
        # 2026-11-08 and on days no run has filled): prepaid-term revenue at list price over the term,
        # the organic-cohort trial credit minus `trial_credit_usd_day`, and the organic blended rate.
        ("prepaid_revenue_usd_day", "FLOAT64"),
        ("trial_credit_organic_delta_usd_day", "FLOAT64"),
        ("trial_conversion_rate_organic", "FLOAT64"),
        # Added 2026-12-31 (nullable; organic standard-trial conversion split by billing interval,
        # NULL when that interval's organic cohort is empty or before backfill).
        ("conversion_rate_month_organic", "FLOAT64"),
        ("conversion_rate_year_organic", "FLOAT64"),
    ],
    "unit_cost_user_day": [
        ("date", "DATE"),
        ("uid_hash", "STRING"),
        ("cohort", "STRING"),
        ("plan", "STRING"),
        ("attempts", "INT64"),
        ("unpriced_attempts", "INT64"),
        ("tx_sec", "FLOAT64"),
    ]
    + [(c, "FLOAT64") for c in COMPS]
    + [
        ("run_id", "STRING"),
        ("computed_at", "TIMESTAMP"),
        ("inputs_settled", "BOOL"),
        # Added 2026-12-10 (nullable; `ensure_table` adds it before the first load, no backfill).
        # Stripe trial running at 00:00 UTC of the usage day; NULL when the trial pull was unavailable.
        ("trial", "BOOL"),
    ],
}
CLUSTER = {
    "unit_cost_daily": ["segment_type", "segment", "component"],
    "unit_cost_reconciliation": ["pool"],
    "plan_revenue_daily": ["plan"],
    "unit_cost_user_day": ["cohort", "plan"],
}

SCHEMAS.update(load_mercury.SCHEMAS)
CLUSTER.update(load_mercury.CLUSTER)

# Measured Stripe processing fees (net of refunds), refreshed with the daily run
# from balance transactions. Dark while the restricted key lacks the scope: a
# skipped artifact means no table reads, writes or creation, exactly like Mercury.
SCHEMAS["stripe_fee_daily"] = [
    ("date", "DATE"),
    ("fee_usd", "NUMERIC"),
    ("volume_usd", "NUMERIC"),
    ("transaction_count", "INT64"),
    ("foreign_transaction_count", "INT64"),
    ("run_id", "STRING"),
    ("computed_at", "TIMESTAMP"),
    # SCA-5490 ruling (g): fees on subscription-invoice charges plus Stripe Billing fees.
    # NULL on rows from runs before the split (or when the split is unavailable).
    ("subscription_fee_usd", "NUMERIC"),
    # David 2026-12-04: subscription fees recognized over the billing period each
    # charge paid for (the MRR basis). NULL unless invoice periods were readable.
    ("subscription_fee_recognized_usd", "NUMERIC"),
]
CLUSTER["stripe_fee_daily"] = ["run_id"]
STRIPE_FEE_KEYS = {"date", "fee_usd", "volume_usd", "transaction_count", "foreign_transaction_count"}
STRIPE_FEE_SPLITS = {"invoice_charges", "expanded_source", "unavailable"}

# Soniox prepaid-balance snapshots (the org key has no usage/invoice API) and
# the per-UTC-day spend derived from consecutive snapshots. Dark while the org
# key is unmounted: a skipped artifact creates and writes nothing.
SCHEMAS["vendor_balance_snapshot"] = [
    ("date", "DATE"),
    ("ts", "TIMESTAMP"),
    ("vendor", "STRING"),
    ("used_usd", "NUMERIC"),
    ("available_usd", "NUMERIC"),
    ("invoice_billing_enabled", "BOOL"),
    ("run_id", "STRING"),
    ("computed_at", "TIMESTAMP"),
]
CLUSTER["vendor_balance_snapshot"] = ["vendor"]
SNAPSHOT_KEYS = {"status", "vendor", "ts", "used_usd", "available_usd", "invoice_billing_enabled"}
SCHEMAS["vendor_balance_spend_daily"] = [
    ("date", "DATE"),
    ("vendor", "STRING"),
    ("usd", "NUMERIC"),
    ("flag", "STRING"),
    ("interval_start", "TIMESTAMP"),
    ("interval_end", "TIMESTAMP"),
    ("run_id", "STRING"),
    ("computed_at", "TIMESTAMP"),
]
CLUSTER["vendor_balance_spend_daily"] = ["vendor", "flag"]

# Modelled Modulate STT cost: measured Prometheus audio seconds x the committed
# live/REST prices. Dark while an input is missing; never a guessed number.
SCHEMAS["stt_modulate_modelled_daily"] = [
    ("date", "DATE"),
    ("audio_seconds", "FLOAT64"),
    ("live_seconds", "FLOAT64"),
    ("rest_stt_seconds", "FLOAT64"),
    ("lid_seconds", "FLOAT64"),
    ("rest_price_usd_per_hour", "NUMERIC"),
    ("lid_price_usd_per_hour", "NUMERIC"),
    ("usd", "NUMERIC"),
    ("price_usd_per_hour", "NUMERIC"),
    ("price_as_of", "DATE"),
    ("method", "STRING"),
    ("run_id", "STRING"),
    ("computed_at", "TIMESTAMP"),
]
CLUSTER["stt_modulate_modelled_daily"] = ["run_id"]
MODULATE_ROW_KEYS = {"date", "audio_seconds", "live_seconds", "rest_stt_seconds", "lid_seconds", "usd"}


SCHEMAS["spend_daily"] = [
    ("date", "DATE"),
    ("line", "STRING"),
    ("source", "STRING"),
    ("status", "STRING"),
    ("usd", "FLOAT64"),
    ("in_all_in", "BOOL"),
    ("in_margin_basis", "BOOL"),
    ("basis_class", "STRING"),
    ("basis_version", "STRING"),
    ("note", "STRING"),
    ("inputs_settled", "BOOL"),
    ("run_id", "STRING"),
    ("computed_at", "TIMESTAMP"),
]
CLUSTER["spend_daily"] = ["line", "source"]
SCHEMAS["spend_daily_gcp_sku"] = [
    ("date", "DATE"),
    ("project_class", "STRING"),
    ("service", "STRING"),
    ("sku", "STRING"),
    ("usd_net", "FLOAT64"),
    ("run_id", "STRING"),
    ("computed_at", "TIMESTAMP"),
]
CLUSTER["spend_daily_gcp_sku"] = ["service", "project_class"]
SPEND_SOURCES = {
    "billing_export",
    "openai_admin_api",
    "anthropic_admin_api",
    "soniox_usage_api",
    "deepgram_billing_api",
    "stripe_api",
    "mercury",
    "pinecone",
    "prometheus",
    "rate_card",
}


# The one settled ledger (SCA-5490, line membership basis 2026-11-28.1). Every surface (TV
# chart and tile, KB daily series, hourly meter carry) reads this view or the ledger
# rows under it; none re-derives membership. Variable = in_margin_basis, all-in =
# in_all_in, memo = neither. Cash revenue = reported cash MRR / 30.44 (ruling h).
# Margin 50 (David Zhang 2026-12-19, ANX goal-margin) is one number: the trial-adjusted gross margin
# on profit basis 2026-12-18.1 = (cash MRR + organic trial credit + recognized prepaid terms - Real Prod
# COGS) / that revenue, Real Prod COGS = in_all_in + saas_product_runtime + saas_posthog, trailing 7
# settled days, target >= 50%. Variable and all-in margins are labelled diagnostics.
MARGIN_BASIS_VERSION = "2026-11-28.1"
MARGIN_DAYS_PER_MONTH = 30.44
# Profit basis 2026-12-18.1 (David Zhang 2026-12-18): prepaid terms and organic trial conversion, the
# headline from PROFIT_BASIS_SWITCH (omi-workspace prepaid_basis.HEADLINE_SWITCH). David Zhang 2026-12-19 moved
# the switch from 2026-12-25. A row without the new-basis 7-day figures has no headline basis (NULL): the old
# profit basis is never a headline (David Zhang 2026-12-20); its columns stay in the view as data.
PROFIT_BASIS_VERSION = "2026-12-18.1"
PROFIT_BASIS_SWITCH = "2026-12-19"
# Option A (David 2026-12-06) makes every saas_* line memo without changing the basis
# version string, except Redis (`saas_product_runtime`) and PostHog (`saas_posthog`),
# which David 2026-12-16 moved into real prod COGS (in_all_in, not variable). A remaining
# saas_* row flagged all-in or variable can only be a pre-Option-A row on a date no run
# has restated. Such a date is not current: every reader gaps it until a spend load
# restates it. Redis and PostHog are exempt so both generations count: historical rows
# still have in_all_in false (the view ORs the line names) and a restatement that sets
# in_all_in true does not gap the day or double-count.
MARGIN_CURRENT_BASIS = (
    "(LOGICAL_AND(basis_version = '{v}')"
    " AND COUNTIF(STARTS_WITH(line, 'saas_')"
    " AND line NOT IN ('saas_product_runtime', 'saas_posthog')"
    " AND (in_all_in OR in_margin_basis)) = 0)"
)
# Real prod COGS (David 2026-12-16). in_all_in already excludes prepaid Vertex PT,
# gcp_dev, gcp_one_time and the memo vendors. OR the two product lines so a day whose
# rows still carry in_all_in false (Option A) counts them once; a later day with
# in_all_in true does not count them twice.
_REAL_PROD_COGS = "SUM(IF(in_all_in OR line IN ('saas_product_runtime', 'saas_posthog'), usd, 0))"
MARGIN_DAILY_VIEW = """
CREATE OR REPLACE VIEW `{p}.{ds}.margin_daily`
OPTIONS (description = "Settled daily margin from spend_daily (basis {v}, Option A 2026-12-06; monthly software profit David 2026-12-16): variable = in_margin_basis, fixed_cloud = in_all_in non-variable non-SaaS, all-in = in_all_in, real_prod_cogs = in_all_in plus saas_product_runtime and saas_posthog, memo = basis_class memo (cross-checks excluded); revenue = plan_revenue_daily MRR / {dpm}; trial-adjusted adds plan_revenue_daily.trial_credit_usd_day (from 2026-11-08); headline profit basis {new_basis} from {switch} (prepaid_basis_* columns: + organic trial credit + recognized prepaid terms; Margin 50 = its 7-day gross margin, target 50%), variable and all-in margins are diagnostics. Written by backend/scripts/finops/load_bigquery.py (SCA-5490).")
AS
WITH spend AS (
  SELECT * FROM `{p}.{ds}.spend_daily`
  WHERE status != 'provisional'
  QUALIFY run_id = FIRST_VALUE(run_id) OVER (PARTITION BY date, source ORDER BY computed_at DESC, run_id DESC)
), cost AS (
  SELECT date,
         STRING_AGG(DISTINCT basis_version, ', ' ORDER BY basis_version) AS basis_version,
         {cur} AS current_basis,
         COUNTIF(source = 'billing_export') > 0 AND COUNTIF(line = 'llm_openai') > 0
           AND COUNTIF(source = 'mercury') > 0
           AND COUNTIF(line = 'stripe_fees_subscription') > 0 AS complete,
         -- A day mixing basis versions, or holding a pre-Option-A saas_* cost row other
         -- than Redis or PostHog, is never summed: old and new rows mean different things.
         -- Keep all_in_usd equal to SUM(IF(in_all_in, usd, 0)) so spend_daily, margin_daily,
         -- settled_plan_costs, and the TV wall stack-vs-totals gate always agree on every date;
         -- fixed_cloud_usd isolates Prod Fixed Cloud (excluding any legacy saas_* fixed rows).
         IF({cur}, SUM(IF(in_margin_basis, usd, 0)), NULL) AS variable_usd,
         IF({cur}, SUM(IF(in_all_in, usd, 0)), NULL) AS all_in_usd,
         IF({cur},
            SUM(IF(in_all_in AND NOT in_margin_basis AND NOT STARTS_WITH(line, 'saas_'), usd, 0)),
            NULL) AS fixed_cloud_usd,
         IF({cur}, SUM(IF(basis_class = 'memo', usd, 0)), NULL) AS memo_usd,
         IF({cur}, {real_prod}, NULL) AS real_prod_cogs_usd,
         MAX(computed_at) AS computed_at
  FROM spend GROUP BY date
), revenue AS (
  SELECT date, SUM(mrr_usd) AS mrr_usd,
         MAX(trial_credit_usd_day) AS trial_credit_usd_day,
         MAX(prepaid_revenue_usd_day) AS prepaid_revenue_usd_day,
         MAX(trial_credit_organic_delta_usd_day) AS trial_credit_organic_delta_usd_day,
         MAX(trial_conversion_rate_organic) AS trial_conversion_rate_organic
  FROM (SELECT * FROM `{p}.{ds}.plan_revenue_daily`
        QUALIFY run_id = FIRST_VALUE(run_id) OVER (PARTITION BY date ORDER BY computed_at DESC, run_id DESC)) AS plans
  GROUP BY date
  -- Qualify inputs because HAVING resolves bare names to the MAX aliases above.
  HAVING date < DATE '2026-12-01' OR COUNTIF(plans.trial_credit_usd_day IS NULL
    OR plans.trial_credit_organic_delta_usd_day IS NULL OR plans.prepaid_revenue_usd_day IS NULL) = 0
), daily AS (
  SELECT cost.* REPLACE (cost.complete AND (cost.date < DATE '2026-12-01' OR revenue.mrr_usd IS NOT NULL) AS complete),
         revenue.mrr_usd, revenue.mrr_usd / {dpm} AS revenue_day_usd,
         revenue.trial_credit_usd_day,
         revenue.prepaid_revenue_usd_day, revenue.trial_credit_organic_delta_usd_day,
         revenue.trial_conversion_rate_organic,
         -- Profit basis 2026-12-18.1: published credit + organic delta + prepaid-term revenue.
         -- The delta is the cohort change applied to the published credit; never below no credit.
         revenue.mrr_usd / {dpm}
           + GREATEST(0, revenue.trial_credit_usd_day + revenue.trial_credit_organic_delta_usd_day)
           + revenue.prepaid_revenue_usd_day AS prepaid_basis_revenue_day_usd,
         complete AND current_basis AND revenue.mrr_usd > 0 AS usable,
         complete AND current_basis AND revenue.mrr_usd > 0
           AND revenue.trial_credit_usd_day IS NOT NULL AS trial_usable,
         complete AND current_basis AND revenue.mrr_usd > 0
           AND revenue.trial_credit_usd_day IS NOT NULL
           AND revenue.trial_credit_organic_delta_usd_day IS NOT NULL
           AND revenue.prepaid_revenue_usd_day IS NOT NULL AS prepaid_basis_usable
  FROM cost LEFT JOIN revenue USING (date)
), windowed AS (
  SELECT *,
    COUNTIF(usable) OVER w AS usable_7d,
    SUM(IF(usable, variable_usd, NULL)) OVER w AS variable_sum_7d,
    SUM(IF(usable, all_in_usd, NULL)) OVER w AS all_in_sum_7d,
    SUM(IF(usable, fixed_cloud_usd, NULL)) OVER w AS fixed_cloud_sum_7d,
    SUM(IF(usable, revenue_day_usd, NULL)) OVER w AS revenue_sum_7d,
    COUNTIF(trial_usable) OVER w AS trial_usable_7d,
    SUM(IF(trial_usable, trial_credit_usd_day, NULL)) OVER w AS trial_credit_sum_7d,
    -- Usable mean (real_prod_cogs_usd_7d) and the trial-usable sum the monthly profit
    -- uses. When trial_usable_7d = 7 every day in the frame is usable, so the two
    -- populations are the same seven days.
    SUM(IF(usable, real_prod_cogs_usd, NULL)) OVER w AS real_prod_cogs_usable_sum_7d,
    SUM(IF(trial_usable, real_prod_cogs_usd, NULL)) OVER w AS real_prod_cogs_sum_7d,
    COUNTIF(prepaid_basis_usable) OVER w AS prepaid_basis_usable_7d,
    SUM(IF(prepaid_basis_usable, prepaid_basis_revenue_day_usd, NULL)) OVER w AS prepaid_basis_revenue_sum_7d,
    SUM(IF(prepaid_basis_usable, prepaid_revenue_usd_day, NULL)) OVER w AS prepaid_revenue_sum_7d,
    SUM(IF(prepaid_basis_usable, real_prod_cogs_usd, NULL)) OVER w AS prepaid_basis_cogs_sum_7d
  FROM daily
  WINDOW w AS (ORDER BY UNIX_DATE(date) RANGE BETWEEN 6 PRECEDING AND CURRENT ROW)
)
SELECT date, basis_version, current_basis, complete, variable_usd, all_in_usd, memo_usd, mrr_usd,
       revenue_day_usd,
       IF(usable, 100 * (1 - SAFE_DIVIDE(variable_usd, revenue_day_usd)), NULL) AS variable_margin_pct,
       IF(usable, 100 * (1 - SAFE_DIVIDE(all_in_usd, revenue_day_usd)), NULL) AS all_in_margin_pct,
       IF(usable_7d = 7, variable_sum_7d / 7, NULL) AS variable_usd_7d,
       IF(usable_7d = 7, all_in_sum_7d / 7, NULL) AS all_in_usd_7d,
       IF(usable_7d = 7, revenue_sum_7d / 7, NULL) AS revenue_day_usd_7d,
       IF(usable_7d = 7, 100 * (1 - SAFE_DIVIDE(variable_sum_7d, revenue_sum_7d)), NULL) AS variable_margin_pct_7d,
       IF(usable_7d = 7, 100 * (1 - SAFE_DIVIDE(all_in_sum_7d, revenue_sum_7d)), NULL) AS all_in_margin_pct_7d,
       computed_at,
       fixed_cloud_usd,
       IF(usable_7d = 7, fixed_cloud_sum_7d / 7, NULL) AS fixed_cloud_usd_7d,
       trial_credit_usd_day,
       IF(trial_usable, 100 * (1 - SAFE_DIVIDE(variable_usd, revenue_day_usd + trial_credit_usd_day)), NULL) AS trial_adjusted_variable_margin_pct,
       IF(trial_usable_7d = 7, 100 * (1 - SAFE_DIVIDE(variable_sum_7d, revenue_sum_7d + trial_credit_sum_7d)), NULL) AS trial_adjusted_variable_margin_pct_7d,
       real_prod_cogs_usd,
       IF(usable_7d = 7, real_prod_cogs_usable_sum_7d / 7, NULL) AS real_prod_cogs_usd_7d,
       IF(trial_usable, revenue_day_usd + trial_credit_usd_day, NULL) AS trial_adjusted_revenue_day_usd,
       IF(trial_usable_7d = 7, (revenue_sum_7d + trial_credit_sum_7d) / 7, NULL) AS trial_adjusted_revenue_day_usd_7d,
       IF(trial_usable, (revenue_day_usd + trial_credit_usd_day - real_prod_cogs_usd) * {dpm}, NULL) AS monthly_software_profit_usd,
       IF(trial_usable_7d = 7, ((revenue_sum_7d + trial_credit_sum_7d - real_prod_cogs_sum_7d) / 7) * {dpm}, NULL) AS monthly_software_profit_usd_7d,
       IF(trial_usable, 100 * (1 - SAFE_DIVIDE(real_prod_cogs_usd, revenue_day_usd + trial_credit_usd_day)), NULL) AS trial_adjusted_gross_margin_pct,
       IF(trial_usable_7d = 7, 100 * (1 - SAFE_DIVIDE(real_prod_cogs_sum_7d, revenue_sum_7d + trial_credit_sum_7d)), NULL) AS trial_adjusted_gross_margin_pct_7d,
       -- Median of the seven trial-usable days. PERCENTILE_CONT cannot use a RANGE
       -- frame; ARRAY_AGG ordered inside a correlated subquery can. The fourth
       -- sorted value is the middle of seven, so one spiked day cannot move it.
       (
         SELECT IF(ARRAY_LENGTH(sorted) = 7, sorted[OFFSET(3)], NULL)
         FROM (
           SELECT ARRAY_AGG(profit IGNORE NULLS ORDER BY profit) AS sorted
           FROM (
             SELECT (revenue_day_usd + trial_credit_usd_day - real_prod_cogs_usd) * {dpm} AS profit
             FROM daily
             WHERE trial_usable
               AND date BETWEEN DATE_SUB(w.date, INTERVAL 6 DAY) AND w.date
           )
         )
       ) AS monthly_software_profit_median_usd_7d,
       (
         SELECT IF(ARRAY_LENGTH(sorted) = 7, sorted[OFFSET(3)], NULL)
         FROM (
           SELECT ARRAY_AGG(margin IGNORE NULLS ORDER BY margin) AS sorted
           FROM (
             SELECT 100 * (1 - SAFE_DIVIDE(real_prod_cogs_usd, revenue_day_usd + trial_credit_usd_day)) AS margin
             FROM daily
             WHERE trial_usable
               AND date BETWEEN DATE_SUB(w.date, INTERVAL 6 DAY) AND w.date
           )
         )
       ) AS trial_adjusted_gross_margin_median_pct_7d,
       -- Profit basis 2026-12-18.1 (David Zhang 2026-12-18), the headline from {switch} (David Zhang
       -- 2026-12-19); profit_headline_basis_version names the headline for readers.
       prepaid_revenue_usd_day, trial_credit_organic_delta_usd_day, trial_conversion_rate_organic,
       IF(prepaid_basis_usable, prepaid_basis_revenue_day_usd, NULL) AS prepaid_basis_revenue_day_usd,
       IF(prepaid_basis_usable_7d = 7, prepaid_revenue_sum_7d / 7, NULL) AS prepaid_revenue_usd_day_7d,
       IF(prepaid_basis_usable, (prepaid_basis_revenue_day_usd - real_prod_cogs_usd) * {dpm}, NULL)
         AS prepaid_basis_monthly_software_profit_usd,
       IF(prepaid_basis_usable_7d = 7, ((prepaid_basis_revenue_sum_7d - prepaid_basis_cogs_sum_7d) / 7) * {dpm}, NULL)
         AS prepaid_basis_monthly_software_profit_usd_7d,
       IF(prepaid_basis_usable_7d = 7, 100 * (1 - SAFE_DIVIDE(prepaid_basis_cogs_sum_7d, prepaid_basis_revenue_sum_7d)), NULL)
         AS prepaid_basis_gross_margin_pct_7d,
       -- Only a row whose new-basis 7-day figures exist has a headline; otherwise NULL (unavailable),
       -- never the old profit basis (David Zhang 2026-12-20).
       IF(CURRENT_DATE() >= DATE '{switch}' AND prepaid_basis_usable_7d = 7, '{new_basis}', NULL)
         AS profit_headline_basis_version
FROM windowed AS w
""".replace("{cur}", MARGIN_CURRENT_BASIS).replace("{real_prod}", _REAL_PROD_COGS)


RECOGNIZED_NOTE = "billing period"


def check_recognition_boundary(rows: list[dict], query=None) -> None:
    """Refuse to load recognized subscription fees over cash-timed days (SCA-6832, panel F1).

    A charge from RECOGNITION_FROM on is spread over its billing period. If a day between
    RECOGNITION_FROM and this run's first recognized day still holds its cash-timed
    `stripe_fees_subscription`, that charge's fee would sit there in full and again in
    this run's slices. The run then fails, naming the spend backfill that restates the gap;
    a run that itself starts on or before RECOGNITION_FROM needs no check.
    """
    days = sorted(
        r["date"] for r in rows if r["line"] == "stripe_fees_subscription" and RECOGNIZED_NOTE in (r.get("note") or "")
    )
    if not days or days[0] <= RECOGNITION_FROM:
        return
    sql = (
        "SELECT COUNT(*) AS n FROM `%s.%s.spend_daily` WHERE line = 'stripe_fees_subscription' "
        "AND date >= DATE('%s') AND date < DATE('%s') AND STRPOS(IFNULL(note, ''), '%s') = 0"
    ) % (PROJECT, DATASET, RECOGNITION_FROM, days[0], RECOGNIZED_NOTE)
    query = query or (lambda q: json.loads(bq(["query", "--use_legacy_sql=false", "--format=json"], stdin=q)))
    stale = int(query(sql)[0]["n"])
    if stale:
        raise SystemExit(
            "%d spend_daily day(s) from %s to %s still hold cash-timed subscription fees; run the spend "
            "backfill from %s or earlier (FINOPS_SPEND_BACKFILL_FROM) before loading recognized fees"
            % (stale, RECOGNITION_FROM, days[0], RECOGNITION_FROM)
        )


def apply_receipts(rows, receipts):
    """Use only observations available on or before the usage date."""
    for row in rows:
        day = max((d for d in receipts if d <= row["date"]), default=None)
        if day is None:
            raise ValueError("no prior PostHog receipt")
        note = (
            "PostHog net receipt delta by UTC read date"
            if day == row["date"]
            else f"PostHog receipt carried from {day}"
        )
        row.update(usd=receipts[day], status="estimate", note=note)


def load_spend_daily(
    raw: pathlib.Path,
    derived: pathlib.Path,
    run_id: str,
    computed_at: str,
    ensure_table,
    load_replace,
    query=None,
    replaced: set | None = None,
) -> dict:
    """Replace each producer's spend dates; add every replaced date to `replaced` when given."""
    path = derived / "spend_daily.json"
    if not path.exists():
        return {}
    artifact = json.loads(path.read_text())
    # Mercury's existing loader retained older annual history when deriving these
    # rates. Reassemble offline with those exact rates, without a second BQ read.
    rates = read(derived, "mercury_run_rates.json")
    if rates is not None:
        window = artifact["modelled_window"]
        if window:
            artifact = assemble(raw, derived, min(window), max(window), artifact["frontier"], mercury_rates=rates)
    frontier = dt.date.fromisoformat(artifact["frontier"]).isoformat()
    posthog = [r for r in artifact["rows"] if r["line"] == "saas_posthog" and r["date"] >= "2026-12-01"]
    if posthog:
        sql = (
            "SELECT date, usd FROM `%s.%s.posthog_receipt_daily` WHERE date <= DATE('%s') ORDER BY date DESC LIMIT 1000"
            % (PROJECT, DATASET, max(r["date"] for r in posthog))
        )
        fetch = query or (
            lambda q: json.loads(bq(["query", "--use_legacy_sql=false", "--format=json", "--max_rows=1000"], stdin=q))
        )
        receipts = {r["date"]: float(r["usd"]) for r in fetch(sql)}
        apply_receipts(posthog, receipts)
    scopes = artifact["scopes"]
    if not set(scopes) <= SPEND_SOURCES:
        raise ValueError("producer may only replace its own spend sources")
    keys = set()
    for row in artifact["rows"]:
        key = tuple(row[k] for k in ("date", "line", "source", "status"))
        if (
            key in keys
            or row["source"] not in scopes
            or row["date"] not in scopes[row["source"]]
            or row["date"] > frontier
            or row["status"] not in {"billed", "measured", "estimate", "carry"}
            or row["inputs_settled"] is not True
        ):
            raise ValueError("invalid settled spend row")
        keys.add(key)
    ensure_table("spend_daily")
    check_recognition_boundary(artifact["rows"], query)
    detail = json.loads((derived / "spend_daily_gcp_sku.json").read_text())
    companion = None
    if "billing_export" in scopes:
        ensure_table("spend_daily_gcp_sku")
        companion = (
            "spend_daily_gcp_sku",
            [dict(r, run_id=run_id, computed_at=computed_at) for r in detail],
            scopes["billing_export"],
        )
    loaded = 0
    for source, dates in sorted(scopes.items()):
        for day in dates:
            if dt.date.fromisoformat(day).isoformat() != day or day > frontier:
                raise ValueError("invalid spend replacement date")
        # Basis 2026-11-28.1 has no cash/model preference to re-evaluate: Modulate spend
        # is the Mercury run rate and the model is a memo cross-check.
        housekeeping = """
DELETE FROM `{p}.{ds}.spend_daily` WHERE status = 'provisional' AND date < DATE('{frontier}');
""".format(p=PROJECT, ds=DATASET, frontier=frontier)
        rows = [dict(r, run_id=run_id, computed_at=computed_at) for r in artifact["rows"] if r["source"] == source]
        loaded += load_replace(
            "spend_daily",
            rows,
            dates,
            extra_delete=" AND source = '%s'" % source,
            after_insert=housekeeping,
            related=companion if source == "billing_export" else None,
        )
        if replaced is not None:
            replaced.update(dates)
    ensure_table("plan_revenue_daily")  # the view joins it; creates the schema only, never rows
    ensure_table("margin_daily")  # the view over the rows just loaded
    result = {"spend_daily": loaded}
    if companion is not None:
        result["spend_daily_gcp_sku"] = len(detail)
    return result


def load_stripe_fees(raw: pathlib.Path, run_id: str, computed_at: str, ensure_table, load_replace) -> dict:
    path = raw / "stripe_fee_daily.json"
    if not path.exists():
        return {}
    snapshot = json.loads(path.read_text())
    if snapshot.get("status") == "skipped":
        return {}  # unavailable is not zero: no rows, no table creation, no guess
    keys = set(snapshot) - {"split"}
    if keys != {"status", "start", "end", "rows"} or snapshot["status"] != "ready":
        raise SystemExit("invalid Stripe fee artifact")
    split = snapshot.get("split", "unavailable")
    if split not in STRIPE_FEE_SPLITS:
        raise SystemExit("invalid Stripe fee split")
    expected = STRIPE_FEE_KEYS | ({"subscription_fee_usd"} if split != "unavailable" else set())
    expected |= {"subscription_fee_recognized_usd"} if split == "invoice_charges" else set()
    window = set(load_mercury.days(snapshot["start"], snapshot["end"]))
    if sorted(r.get("date") for r in snapshot["rows"]) != sorted(window):
        raise SystemExit("invalid Stripe fee aggregate: exactly one row per window day")  # a gap would delete a day
    for row in snapshot["rows"]:
        if set(row) != expected or row["date"] not in window:
            raise SystemExit("invalid Stripe fee aggregate")
        for key in ("fee_usd", "subscription_fee_usd", "subscription_fee_recognized_usd"):
            if key in row and (row[key] is None or not math.isfinite(float(row[key]))):
                raise SystemExit("invalid Stripe fee amount")
        counts = (row["transaction_count"], row["foreign_transaction_count"])
        if any(type(c) is not int or c < 0 for c in counts):
            raise SystemExit("invalid Stripe fee counts")
        if row["volume_usd"] is None or float(row["volume_usd"]) < 0:
            raise SystemExit("invalid Stripe fee volume")
        # fee_usd may be negative: refunds return fees on their own day.
    dates = sorted(window)
    ensure_table("stripe_fee_daily")
    rows = [dict(row, run_id=run_id, computed_at=computed_at) for row in snapshot["rows"]]
    return {"stripe_fee_daily": load_replace("stripe_fee_daily", rows, dates)}


def load_vendor_balance(raw: pathlib.Path, run_id: str, computed_at: str, ensure_table, load_replace, bq) -> dict:
    """Insert today's Soniox balance snapshot, then republish the derived daily
    spend over the trailing snapshot window (recomputed whole, so the spread and
    reset rules can change without backfilling). Dark while the artifact is
    skipped: no table reads, writes or creation."""
    path = raw / "vendor_balance_snapshot.json"
    if not path.exists():
        return {}
    snapshot = json.loads(path.read_text())
    if snapshot.get("status") == "skipped":
        return {}
    if set(snapshot) != SNAPSHOT_KEYS or snapshot["status"] != "ready":
        raise SystemExit("invalid vendor balance artifact")
    if snapshot["vendor"] != pull_vendor_balance.VENDOR:
        raise SystemExit("unknown vendor balance vendor")
    if not str(snapshot["ts"]).endswith("Z"):
        raise SystemExit("vendor balance ts must be UTC ISO with Z")
    # Re-render through the NUMERIC contract so an artifact written by an older
    # image can never reach BigQuery with more than nine fractional digits.
    try:
        snapshot["used_usd"] = pull_vendor_balance.numeric_usd(pull_vendor_balance.usd(snapshot["used_usd"]))
        snapshot["available_usd"] = pull_vendor_balance.numeric_usd(pull_vendor_balance.usd(snapshot["available_usd"]))
    except pull_vendor_balance.BalanceError as error:
        # Same rule as the puller: an unusable value is a bounded skip, never a failed daily job.
        print("vendor balance artifact skipped: %s" % error.reason, file=sys.stderr)
        return {}
    if type(snapshot["invoice_billing_enabled"]) is not bool:
        raise SystemExit("invalid vendor balance invoice flag")
    vendor = snapshot["vendor"]
    day = snapshot["ts"][:10]
    ensure_table("vendor_balance_snapshot")
    loaded = {
        "vendor_balance_snapshot": load_replace(
            "vendor_balance_snapshot",
            [dict(snapshot, date=day, run_id=run_id, computed_at=computed_at)],
            [day],
            extra_delete=" AND vendor = '%s'" % vendor,
        )
    }
    # Read the trailing snapshots back (including this run's) and rederive spend.
    sql = (
        "SELECT FORMAT_TIMESTAMP('%%Y-%%m-%%dT%%H:%%M:%%SZ', ts) AS ts, used_usd "
        "FROM `%s.%s.vendor_balance_snapshot` "
        "WHERE vendor = '%s' AND date >= DATE_SUB(CURRENT_DATE(), INTERVAL 40 DAY) "
        "ORDER BY ts"
    ) % (PROJECT, DATASET, vendor)
    rows = json.loads(bq(["query", "--use_legacy_sql=false", "--format=json"], stdin=sql))
    deltas = pull_vendor_balance.daily_deltas(rows)
    if not deltas:
        return loaded  # first snapshot: baseline only, no spend rows yet
    for row in deltas:
        if not {"date", "vendor", "usd", "flag", "interval_start", "interval_end"} <= set(row):
            raise SystemExit("invalid vendor balance delta row")
    dates = sorted({row["date"] for row in deltas})
    ensure_table("vendor_balance_spend_daily")
    loaded["vendor_balance_spend_daily"] = load_replace(
        "vendor_balance_spend_daily",
        [dict(row, run_id=run_id, computed_at=computed_at) for row in deltas],
        dates,
        extra_delete=" AND vendor = '%s'" % vendor,
    )
    return loaded


def load_modulate_modelled(raw: pathlib.Path, run_id: str, computed_at: str, ensure_table, load_replace) -> dict:
    path = raw / "stt_modulate_modelled_daily.json"
    if not path.exists():
        return {}
    artifact = json.loads(path.read_text())
    if artifact.get("status") == "skipped":
        return {}
    required = {"status", "method", "rows"} | {
        prefix + key
        for prefix in ("", "rest_", "lid_")
        for key in ("price_usd_per_hour", "price_source", "price_as_of")
    }
    if set(artifact) != required or artifact["status"] != "ready" or artifact["method"] != "modelled":
        raise SystemExit("invalid Modulate modelled artifact")
    for prefix in ("", "rest_", "lid_"):
        dt.date.fromisoformat(artifact[prefix + "price_as_of"])
        try:
            price = Decimal(str(artifact[prefix + "price_usd_per_hour"]))
            if not price.is_finite() or price <= 0:
                raise ValueError("invalid price")
        except (ValueError, InvalidOperation):
            raise SystemExit("invalid Modulate modelled price") from None
    for row in artifact["rows"]:
        if set(row) != MODULATE_ROW_KEYS:
            raise SystemExit("invalid Modulate modelled row")
        for key in MODULATE_ROW_KEYS - {"date"}:
            try:
                amount = Decimal(str(row[key]))
                if not amount.is_finite() or amount < 0:
                    raise ValueError("invalid amount")
            except (ValueError, InvalidOperation):
                raise SystemExit("invalid Modulate modelled amounts") from None
    dates = sorted({row["date"] for row in artifact["rows"]})
    ensure_table("stt_modulate_modelled_daily")
    rows = [
        dict(
            row,
            price_usd_per_hour=artifact["price_usd_per_hour"],
            rest_price_usd_per_hour=artifact["rest_price_usd_per_hour"],
            lid_price_usd_per_hour=artifact["lid_price_usd_per_hour"],
            price_as_of=artifact["price_as_of"],
            method="modelled",
            run_id=run_id,
            computed_at=computed_at,
        )
        for row in artifact["rows"]
    ]
    return {"stt_modulate_modelled_daily": load_replace("stt_modulate_modelled_daily", rows, dates)}


def _bq_cmd() -> list[str]:
    """The `bq` command prefix: real CLI locally, the ADC stub on Cloud Run."""
    if AUTH_MODE == "cloudrun":
        return [sys.executable, str(HERE / "bq_stub.py")]
    return ["bq"]


def bq(args: list[str], stdin: str | None = None, timeout: int = 1800) -> str:
    p = subprocess.run(
        _bq_cmd() + ["--project_id=" + PROJECT] + args, input=stdin, capture_output=True, text=True, timeout=timeout
    )
    if p.returncode != 0:
        raise SystemExit("bq %s failed:\n%s\n%s" % (" ".join(args[:3]), p.stdout[-1500:], p.stderr[-2000:]))
    return p.stdout


def _view_query(ref: str) -> str | None:
    """The stored SQL of an existing view, or None when it is absent or unreadable."""
    try:
        p = subprocess.run(
            _bq_cmd() + ["--project_id=" + PROJECT, "show", "--format=json", ref],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    try:
        return (json.loads(p.stdout).get("view") or {}).get("query")
    except ValueError:
        return None


def ensure_dataset() -> None:
    p = subprocess.run(
        _bq_cmd() + ["--project_id=" + PROJECT, "show", "--format=json", "--dataset", "%s:%s" % (PROJECT, DATASET)],
        capture_output=True,
        text=True,
    )
    if p.returncode == 0:
        loc = json.loads(p.stdout).get("location")
        if loc != LOCATION:
            raise SystemExit("dataset %s exists in %s, expected %s" % (DATASET, loc, LOCATION))
        sys.stderr.write("dataset %s.%s exists (%s)\n" % (PROJECT, DATASET, loc))
        return
    bq(
        [
            "mk",
            "--dataset",
            "--location=" + LOCATION,
            "--description=Omi finops: daily true user unit cost, reconciliation and plan revenue. "
            "Written by backend/scripts/finops/run_unit_cost.py. Hashed uids only.",
            "%s:%s" % (PROJECT, DATASET),
        ]
    )
    sys.stderr.write("created dataset %s.%s in %s\n" % (PROJECT, DATASET, LOCATION))


def ensure_table(name: str) -> None:
    """Create the table when absent; when present, reconcile its columns to SCHEMAS[name] first."""
    if name == "margin_daily":  # a view: rewritten whenever its definition differs, so it never drifts
        ddl = MARGIN_DAILY_VIEW.format(
            p=PROJECT,
            ds=DATASET,
            v=MARGIN_BASIS_VERSION,
            dpm=MARGIN_DAYS_PER_MONTH,
            switch=PROFIT_BASIS_SWITCH,
            new_basis=PROFIT_BASIS_VERSION,
        )
        live = _view_query("%s:%s.margin_daily" % (PROJECT, DATASET))
        if live is not None and live.strip() == ddl.split("\nAS\n", 1)[1].strip():
            # Unchanged: leave it alone so its table-level grants (the TV reader) stay untouched.
            sys.stderr.write("view margin_daily current (basis %s)\n" % MARGIN_BASIS_VERSION)
            return
        bq(["query", "--use_legacy_sql=false", "--format=none"], stdin=ddl)
        sys.stderr.write("replaced view margin_daily (basis %s); re-check its reader grants\n" % MARGIN_BASIS_VERSION)
        return
    ref = "%s:%s.%s" % (PROJECT, DATASET, name)
    p = subprocess.run(
        _bq_cmd() + ["--project_id=" + PROJECT, "show", "--format=json", ref], capture_output=True, text=True
    )
    if p.returncode == 0:
        sys.stderr.write("table %s exists\n" % name)
        ensure_columns(name)
        return
    if name == "spend_daily":
        keys = {"date", "line", "source", "status"}
        columns = ", ".join(c + " " + t + (" NOT NULL" if c in keys else "") for c, t in SCHEMAS[name])
        bq(
            ["query", "--use_legacy_sql=false", "--format=none"],
            stdin=(
                "CREATE TABLE IF NOT EXISTS `%s.%s.spend_daily` (%s, "
                "PRIMARY KEY (date, line, source, status) NOT ENFORCED) "
                "PARTITION BY date CLUSTER BY line, source" % (PROJECT, DATASET, columns)
            ),
        )
        return
    schema = ",".join("%s:%s" % (c, t.replace("FLOAT64", "FLOAT").replace("BOOL", "BOOLEAN")) for c, t in SCHEMAS[name])
    bq(
        [
            "mk",
            "--table",
            "--time_partitioning_field=date",
            "--time_partitioning_type=DAY",
            "--clustering_fields=" + ",".join(CLUSTER[name]),
            ref,
            schema,
        ]
    )
    sys.stderr.write("created table %s\n" % name)


# The live table is reconciled to SCHEMAS[name] before every load: a column the
# code added is appended in place (nullable, metadata-only DDL), so the daily
# job keeps working on an older table and old artifacts (missing values load as
# NULL). Columns are never dropped or retyped — a type disagreement is a hard
# stop because it needs a migration, not a guess. A table that does not exist
# is still created whole by `ensure_table`.
_TYPE_ALIASES = {
    "INTEGER": "INT",
    "INT64": "INT",
    "FLOAT": "FLOAT",
    "FLOAT64": "FLOAT",
    "BOOLEAN": "BOOL",
    "BOOL": "BOOL",
}


def _canonical_type(t: str) -> str:
    return _TYPE_ALIASES.get(t.strip().upper(), t.strip().upper())


def ensure_columns(name: str, show=None, run=None) -> list[str]:
    """Add SCHEMAS[name] columns missing from the live table (nullable); returns what was added."""
    ref = "%s:%s.%s" % (PROJECT, DATASET, name)
    show = show or (
        lambda: subprocess.run(
            _bq_cmd() + ["--project_id=" + PROJECT, "show", "--format=json", ref], capture_output=True, text=True
        )
    )
    p = show()
    if p.returncode != 0:
        raise SystemExit("bq show %s failed:\n%s" % (name, p.stderr[-2000:]))
    live = {f["name"]: f.get("type", "") for f in json.loads(p.stdout).get("schema", {}).get("fields", [])}
    wanted = dict(SCHEMAS[name])
    clashes = sorted(
        "%s is %s in the table but %s in code" % (c, live[c] or "?", t)
        for c, t in wanted.items()
        if c in live and _canonical_type(live[c]) != _canonical_type(t)
    )
    if clashes:
        raise SystemExit(
            "table %s disagrees with the loader schema (a migration is required; the loader only adds columns): %s"
            % (name, "; ".join(clashes))
        )
    missing = [c for c in wanted if c not in live]
    if not missing:
        return []
    sql = "ALTER TABLE `%s.%s.%s`\n%s;" % (
        PROJECT,
        DATASET,
        name,
        ",\n".join("ADD COLUMN IF NOT EXISTS %s %s" % (c, wanted[c]) for c in missing),
    )
    (run or (lambda s: bq(["query", "--use_legacy_sql=false", "--format=none"], stdin=s)))(sql)
    sys.stderr.write("table %s: added columns %s\n" % (name, ", ".join(missing)))
    return missing


def remove_stage(stage_ref: str) -> None:
    """Report cleanup failures without masking a failed load or retrying a committed transaction."""
    try:
        subprocess.run(
            _bq_cmd() + ["--project_id=" + PROJECT, "rm", "-f", "-t", stage_ref],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as error:
        sys.stderr.write(f"WARNING: FinOps stage cleanup failed for {stage_ref} ({error})\n")


@contextmanager
def loaded_stage(name: str, rows: list[dict], schema: list[tuple[str, str]], bq_fn):
    """Create with a TTL so even a kill during the load leaves only an expiring table."""
    stage = "_stage_%s_%s" % (name, uuid.uuid4().hex[:12])
    stage_ref = "%s:%s.%s" % (PROJECT, DATASET, stage)
    columns = ", ".join(f"`{column}` {kind}" for column, kind in schema)
    bq_fn(
        ["query", "--use_legacy_sql=false", "--format=none"],
        stdin=(
            f"CREATE TABLE `{PROJECT}.{DATASET}.{stage}` ({columns}) "
            "OPTIONS (expiration_timestamp = TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 24 HOUR));"
        ),
    )
    try:
        # Append to the empty table using its schema. Never replace the table or its expiration.
        with tempfile.NamedTemporaryFile("w", suffix=".json") as fh:
            for row in rows:
                fh.write(json.dumps({c: row.get(c) for c, _ in schema}) + "\n")
            fh.flush()
            bq_fn(["load", "--source_format=NEWLINE_DELIMITED_JSON", "--noautodetect", stage_ref, fh.name])
        yield stage
    finally:
        remove_stage(stage_ref)


def load_replace(
    name: str,
    rows: list[dict],
    dates: list[str],
    extra_delete: str = "",
    after_insert: str = "",
    related: tuple[str, list[dict], list[str]] | None = None,
) -> int:
    """Replace scoped dates transactionally, optionally with a diagnostic table.

    ``extra_delete`` narrows only the primary DELETE (e.g. one source family).
    Both stages load before the transaction. Diagnostic replacement and spend
    housekeeping commit with the primary rows, so readers never see half a pair.
    """
    if not rows and name not in ("spend_daily", "spend_daily_gcp_sku") and related is None:
        sys.stderr.write("  %s: nothing to load\n" % name)
        return 0
    batches = [(name, rows, dates, extra_delete)]
    if related is not None:
        table, detail_rows, detail_dates = related
        batches.append((table, detail_rows, detail_dates, ""))
    statements = []
    with ExitStack() as stages:
        for table, batch, window, extra in batches:
            in_list = ", ".join("DATE('%s')" % dt.date.fromisoformat(d).isoformat() for d in window)
            statements.append(
                "DELETE FROM `%s.%s.%s` WHERE date IN (%s)%s;" % (PROJECT, DATASET, table, in_list, extra)
            )
            if not batch:
                continue  # a known empty window deletes stale rows without fake zeros
            stage = stages.enter_context(loaded_stage(table, batch, SCHEMAS[table], bq))
            columns = ", ".join(c for c, _ in SCHEMAS[table])
            statements.append(
                "INSERT INTO `%s.%s.%s` (%s) SELECT %s FROM `%s.%s.%s`;"
                % (PROJECT, DATASET, table, columns, columns, PROJECT, DATASET, stage)
            )
        sql = "BEGIN TRANSACTION;\n" + "\n".join(statements) + "\n" + after_insert + "\nCOMMIT TRANSACTION;"
        bq(["query", "--use_legacy_sql=false", "--format=none"], stdin=sql)
    sys.stderr.write("  %s: replaced %d dates, inserted %d rows\n" % (name, len(dates), len(rows)))
    return len(rows)


def build_rows(
    derived: pathlib.Path,
    raw: pathlib.Path,
    run_id: str,
    computed_at: str,
    settled_through: str | None,
    snapshot_date: str,
):
    longs = list(csv.DictReader(open(derived / "unit_cost_long.csv")))
    recon = list(csv.DictReader(open(derived / "unit_cost_reconciliation.csv")))
    userday = list(csv.DictReader(open(derived / "user_day_allocated.csv")))
    dates = sorted({r["date"] for r in longs})

    def settled(d):
        return settled_through is None or d <= settled_through

    def f(x):
        return None if x in ("", None) else float(x)

    out = {}
    out["unit_cost_daily"] = [
        {
            "date": r["date"],
            "segment_type": r["segment_type"],
            "segment": r["segment"],
            "component": r["component"],
            "method": r["method"],
            "usd": f(r["usd"]),
            "users": int(r["users"]),
            "usd_per_user_day": f(r["usd_per_user_day"]),
            "run_id": run_id,
            "computed_at": computed_at,
            "inputs_settled": settled(r["date"]),
        }
        for r in longs
    ]
    out["unit_cost_reconciliation"] = [
        {
            "date": r["date"],
            "pool": r["pool"],
            "pool_usd": f(r["pool_usd"]),
            "allocated_usd": f(r["allocated_usd"]),
            "delta_pct": f(r["delta_pct"]),
            "invoice_source": r["invoice_source"],
            "note": r["note"],
            "run_id": run_id,
            "computed_at": computed_at,
            "inputs_settled": r["inputs_settled"] == "True",
        }
        for r in recon
    ]
    out["unit_cost_user_day"] = [
        dict(
            {
                "date": r["date"],
                "uid_hash": r["uid_hash"],
                "cohort": r["cohort"],
                "plan": r["plan"],
                "attempts": int(r["attempts"]),
                "unpriced_attempts": int(r["unpriced_attempts"]),
                "tx_sec": f(r["tx_sec"]),
                "run_id": run_id,
                "computed_at": computed_at,
                "inputs_settled": settled(r["date"]),
                "trial": {"True": True, "False": False}.get(r.get("trial") or ""),
            },
            **{c: f(r[c]) for c in COMPS},
        )
        for r in userday
    ]

    out["plan_revenue_daily"] = plan_revenue_rows(raw, dates, run_id, computed_at, snapshot_date)
    return out, dates


def plan_revenue_rows(raw: pathlib.Path, dates: list[str], run_id: str, computed_at: str, snapshot_date: str):
    """The Stripe book (`stripe_plan_mrr.json`) as plan_revenue_daily rows for each date."""
    trial_by_date: dict[str, dict] = {}
    tp = raw / "trial_conversion_daily.json"
    if tp.exists():
        t_art = json.loads(tp.read_text())
        if t_art.get("status") == "ready":
            for tr in t_art.get("rows") or []:
                trial_by_date[tr["date"]] = tr

    plan_rows = []
    sp = raw / "stripe_plan_mrr.json"
    if sp.exists():
        artifact = json.loads(sp.read_text())
        book = artifact["by_plan"]
        # Store cash once on the date it was observed. D+2 trial/prepaid
        # columns belong to the earlier usage day and are filled separately.
        captured = dt.date.fromisoformat(artifact["snapshot_date"]).isoformat()
        tr = trial_by_date.get(captured) or {}
        for x in book:
            if x["plan"].startswith("unmapped:"):
                continue
            plan_rows.append(
                {
                    "date": captured,
                    "plan": x["plan"],
                    "paying_subs": x["paying_subs"],
                    "trialing_subs": x["trialing_subs"],
                    "mrr_usd": x["mrr_usd"],
                    "arpu_usd": x["arpu_usd"],
                    # NULL on artifacts written before the columns existed.
                    "paying_customers": x.get("paying_customers"),
                    "non_usd_paying_subs": x.get("non_usd_paying_subs"),
                    "standard_trialing_subs": tr.get("standard_trialing_subs"),
                    "long_trialing_subs": tr.get("long_trialing_subs"),
                    "trial_conversion_rate": tr.get("trial_conversion_rate"),
                    "trial_credit_usd_day": tr.get("trial_credit_usd_day"),
                    "prepaid_revenue_usd_day": tr.get("prepaid_revenue_usd_day"),
                    "trial_credit_organic_delta_usd_day": tr.get("trial_credit_organic_delta_usd_day"),
                    "trial_conversion_rate_organic": tr.get("trial_conversion_rate_organic"),
                    "conversion_rate_month_organic": tr.get("conversion_rate_month_organic"),
                    "conversion_rate_year_organic": tr.get("conversion_rate_year_organic"),
                    "snapshot_date": captured,
                    "run_id": run_id,
                    "computed_at": computed_at,
                }
            )
    return plan_rows


TRIAL_COLUMNS = (
    "standard_trialing_subs",
    "long_trialing_subs",
    "trial_conversion_rate",
    "trial_credit_usd_day",
)
# Profit basis 2026-12-18.1 columns: preserved and backfilled alongside, never required by them.
PREPAID_BASIS_COLUMNS = (
    "prepaid_revenue_usd_day",
    "trial_credit_organic_delta_usd_day",
    "trial_conversion_rate_organic",
)
# Organic interval conversion columns: preserved and backfilled independently so older
# artifacts or skipped pulls never wipe populated monthly/yearly organic rates.
ORGANIC_INTERVAL_COLUMNS = (
    "conversion_rate_month_organic",
    "conversion_rate_year_organic",
)


def preserve_existing_plan_trials(plan_rows: list[dict], dates: list[str], bq_fn) -> list[dict]:
    """Preserve prior non-NULL trial columns on dates where this run had no ready trial artifact.

    Prevents a skipped/403 trial-conversion pull (or an older artifact lacking organic interval
    rates) from wiping previously populated trial fields when plan_revenue_daily is replaced
    during a regular run (panel F2).
    """
    missing_dates = sorted(
        {
            r["date"]
            for r in plan_rows
            if r.get("date") in dates
            and (
                all(r.get(c) is None for c in TRIAL_COLUMNS) or all(r.get(c) is None for c in ORGANIC_INTERVAL_COLUMNS)
            )
        }
    )
    if not missing_dates:
        return plan_rows
    in_list = ", ".join("DATE('%s')" % dt.date.fromisoformat(d).isoformat() for d in missing_dates)
    sql = (
        "SELECT FORMAT_DATE('%F', date) AS date, "
        "MAX(standard_trialing_subs) AS standard_trialing_subs, "
        "MAX(long_trialing_subs) AS long_trialing_subs, "
        "MAX(trial_conversion_rate) AS trial_conversion_rate, "
        "MAX(trial_credit_usd_day) AS trial_credit_usd_day, "
        "MAX(prepaid_revenue_usd_day) AS prepaid_revenue_usd_day, "
        "MAX(trial_credit_organic_delta_usd_day) AS trial_credit_organic_delta_usd_day, "
        "MAX(trial_conversion_rate_organic) AS trial_conversion_rate_organic, "
        "MAX(conversion_rate_month_organic) AS conversion_rate_month_organic, "
        "MAX(conversion_rate_year_organic) AS conversion_rate_year_organic "
        "FROM `{p}.{ds}.plan_revenue_daily` "
        "WHERE date IN ({in_list}) "
        "GROUP BY date"
    ).format(p=PROJECT, ds=DATASET, in_list=in_list)
    raw_json = bq_fn(["query", "--use_legacy_sql=false", "--format=json"], stdin=sql)
    prior = {row["date"]: row for row in json.loads(raw_json or "[]") if row.get("date")}
    if not prior:
        return plan_rows
    out = []
    for row in plan_rows:
        d = row.get("date")
        prev = prior.get(d)
        if not prev:
            out.append(row)
            continue
        missing_trials = all(row.get(c) is None for c in TRIAL_COLUMNS)
        missing_intervals = all(row.get(c) is None for c in ORGANIC_INTERVAL_COLUMNS)
        if missing_trials or missing_intervals:
            merged = dict(row)
            if missing_trials:
                for col in ("standard_trialing_subs", "long_trialing_subs"):
                    if prev.get(col) is not None:
                        merged[col] = int(prev[col])
                for col in ("trial_conversion_rate", "trial_credit_usd_day", *PREPAID_BASIS_COLUMNS):
                    if prev.get(col) is not None:
                        merged[col] = float(prev[col])
            if missing_intervals:
                for col in ORGANIC_INTERVAL_COLUMNS:
                    if prev.get(col) is not None:
                        merged[col] = float(prev[col])
            out.append(merged)
        else:
            out.append(row)
    return out


def fill_capture_gap(rows, bq_fn):
    """Interpolate only missing dates bracketed by two observed books."""
    end = dt.date.fromisoformat(rows[0]["date"])
    sql = f"""SELECT date, plan, mrr_usd FROM `{PROJECT}.{DATASET}.plan_revenue_daily`
              WHERE date < DATE '{end}' AND date = snapshot_date
              QUALIFY date = MAX(date) OVER ()"""
    prior = json.loads(bq_fn(["query", "--use_legacy_sql=false", "--format=json"], stdin=sql))
    if not prior:
        return rows
    start = dt.date.fromisoformat(prior[0]["date"])
    span = (end - start).days
    if span == 1:
        return rows
    amounts = {r["plan"]: float(r["mrr_usd"]) for r in prior}
    current = {r["plan"]: float(r["mrr_usd"]) for r in rows}
    if len(amounts) != len(prior) or len(current) != len(rows):
        raise ValueError("duplicate plan in capture")
    # summarize_book emits a plan only when it has counted subscriptions.
    # An absent plan at a complete endpoint contributes zero to that total.
    result = list(rows)
    for offset in range(1, span):
        day = (start + dt.timedelta(days=offset)).isoformat()
        for plan in dict.fromkeys([*current, *amounts]):
            left, right = amounts.get(plan, 0.0), current.get(plan, 0.0)
            result.append(
                dict(
                    date=day,
                    plan=plan,
                    snapshot_date=None,
                    run_id="estimate_" + rows[0]["run_id"],
                    computed_at=rows[0]["computed_at"],
                    mrr_usd=left + (right - left) * offset / span,
                )
            )
    return result


def load_plan_revenue(
    rows: list[dict], dates: list[str], snapshot_date: str, bq_fn, load_replace_fn, fill_trials=None
) -> int:
    """Store the capture and any bracketed estimates together."""
    if not rows:
        return 0
    day = rows[0]["snapshot_date"]
    if any(r["date"] != day or r["snapshot_date"] != day for r in rows):
        raise ValueError("mixed snapshot dates")
    rows = fill_capture_gap(rows, bq_fn)
    window = sorted({r["date"] for r in rows})
    rows = preserve_existing_plan_trials(rows, window, bq_fn)
    count = load_replace_fn("plan_revenue_daily", rows, window)
    if fill_trials is not None:
        fill_trials()
    return count


def update_plan_revenue_trials(raw: pathlib.Path, ensure_table_fn, bq_fn) -> dict[str, int]:
    """Backfill/refresh only the 4 nullable trial columns on existing plan_revenue_daily rows.

    Used by --spend-only backfills so historical MRR/plan rows stay byte-for-byte untouched
    while Option A trial-conversion columns populate from 2026-11-08 onward. Only days whose
    trial credit is still NULL are filled: a settled day keeps the credit written beside its own
    `mrr_usd`, never a later Stripe snapshot's view of which trials had converted.
    """
    tp = raw / "trial_conversion_daily.json"
    if not tp.exists():
        return {}
    art = json.loads(tp.read_text())
    if art.get("status") != "ready":
        return {}
    rows = art.get("rows") or []
    if not rows:
        return {}
    ensure_table_fn("plan_revenue_daily")
    cols = [
        ("date", "DATE"),
        ("standard_trialing_subs", "INT64"),
        ("long_trialing_subs", "INT64"),
        ("trial_conversion_rate", "FLOAT64"),
        ("trial_credit_usd_day", "FLOAT64"),
        *((c, "FLOAT64") for c in PREPAID_BASIS_COLUMNS),
        *((c, "FLOAT64") for c in ORGANIC_INTERVAL_COLUMNS),
    ]
    with loaded_stage("trial_conv", rows, cols, bq_fn) as stage:
        sql = (
            "UPDATE `{p}.{ds}.plan_revenue_daily` AS t "
            "SET standard_trialing_subs = s.standard_trialing_subs, "
            "    long_trialing_subs = s.long_trialing_subs, "
            "    trial_conversion_rate = s.trial_conversion_rate, "
            "    trial_credit_usd_day = s.trial_credit_usd_day "
            "FROM `{p}.{ds}.{stage}` AS s "
            "WHERE t.date = s.date AND t.trial_credit_usd_day IS NULL;"
        ).format(p=PROJECT, ds=DATASET, stage=stage)
        bq_fn(["query", "--use_legacy_sql=false", "--format=none"], stdin=sql)
        # Profit basis 2026-12-18.1 columns fill on their own NULL test, so a backfill adds them to days
        # whose published credit is already set without touching that credit or the MRR.
        sql = (
            "UPDATE `{p}.{ds}.plan_revenue_daily` AS t "
            "SET prepaid_revenue_usd_day = s.prepaid_revenue_usd_day, "
            "    trial_credit_organic_delta_usd_day = s.trial_credit_organic_delta_usd_day, "
            "    trial_conversion_rate_organic = s.trial_conversion_rate_organic "
            "FROM `{p}.{ds}.{stage}` AS s "
            "WHERE t.date = s.date AND t.trial_credit_organic_delta_usd_day IS NULL "
            "AND s.trial_credit_organic_delta_usd_day IS NOT NULL;"
        ).format(p=PROJECT, ds=DATASET, stage=stage)
        bq_fn(["query", "--use_legacy_sql=false", "--format=none"], stdin=sql)
        # Organic interval conversion rates fill on their own NULL test so backfills populate
        # historical settled days without touching trial_credit_usd_day, prepaid columns, or MRR.
        sql = (
            "UPDATE `{p}.{ds}.plan_revenue_daily` AS t "
            "SET conversion_rate_month_organic = COALESCE(t.conversion_rate_month_organic, s.conversion_rate_month_organic), "
            "    conversion_rate_year_organic = COALESCE(t.conversion_rate_year_organic, s.conversion_rate_year_organic) "
            "FROM `{p}.{ds}.{stage}` AS s "
            "WHERE t.date = s.date "
            "AND ((t.conversion_rate_month_organic IS NULL AND s.conversion_rate_month_organic IS NOT NULL) "
            "  OR (t.conversion_rate_year_organic IS NULL AND s.conversion_rate_year_organic IS NOT NULL));"
        ).format(p=PROJECT, ds=DATASET, stage=stage)
        bq_fn(["query", "--use_legacy_sql=false", "--format=none"], stdin=sql)
        sys.stderr.write("  plan_revenue_daily: updated trial columns for %d days\n" % len(rows))
        return {"plan_revenue_daily_trials": len(rows)}


def refresh_settled_plan_allocations(dates: list[str], bq_fn, load_replace_fn) -> dict[str, int]:
    """Re-pin unit_cost_daily ledger_*_total plan allocations for restated spend dates.

    A spend load restates spend_daily rows (and thus settlement_revision) on dates the run's
    own unit-cost rows do not cover: the whole Mercury window, or a --spend-only backfill. Recomputing ONLY ledger_variable_total and
    ledger_all_in_total under each date's existing (run_id, computed_at) keeps Margin by plan
    reconciled without modifying base unit-cost driver rows or historical MRR rows.
    """
    norm_dates = sorted({dt.date.fromisoformat(d).isoformat() for d in dates})
    if not norm_dates:
        return {}
    in_list = ", ".join("DATE('%s')" % d for d in norm_dates)
    fetch_sql = (
        "SELECT FORMAT_DATE('%F', date) AS date, segment_type, segment, component, usd, users, "
        "run_id, FORMAT_TIMESTAMP('%Y-%m-%dT%H:%M:%E6SZ', computed_at) AS computed_at, inputs_settled "
        "FROM `{p}.{ds}.unit_cost_daily` "
        "WHERE date IN ({in_list}) AND segment_type = 'plan' "
        "QUALIFY DENSE_RANK() OVER (PARTITION BY date ORDER BY computed_at DESC, run_id DESC) = 1"
    ).format(p=PROJECT, ds=DATASET, in_list=in_list)
    raw = json.loads(
        bq_fn(["query", "--use_legacy_sql=false", "--format=json", "--max_rows=50000"], stdin=fetch_sql) or "[]"
    )
    by_day: dict[str, list[dict]] = defaultdict(list)
    meta_by_day: dict[str, tuple[str, str]] = {}
    for row in raw:
        if row.get("component") in (VARIABLE_COMPONENT, ALL_IN_COMPONENT):
            continue
        settled_val = row.get("inputs_settled")
        if not (settled_val is True or str(settled_val).lower() == "true"):
            continue
        day = row["date"]
        normalized = dict(row)
        normalized["usd"] = float(row["usd"]) if row.get("usd") is not None else 0.0
        normalized["users"] = int(row["users"]) if row.get("users") is not None else 0
        normalized["inputs_settled"] = True
        by_day[day].append(normalized)
        meta_by_day[day] = (row["run_id"], row["computed_at"])
    days = sorted(by_day)
    if not days:
        return {}
    alloc_rows: list[dict] = []
    alloc_days: list[str] = []
    for i in range(0, len(days), MAX_DATES):
        chunk = days[i : i + MAX_DATES]
        sql = settlement_query(PROJECT, DATASET, chunk)
        res = json.loads(
            bq_fn(
                [
                    "query",
                    "--use_legacy_sql=false",
                    "--format=json",
                    f"--maximum_bytes_billed={MAX_BYTES}",
                    "--job_timeout_ms=30000",
                ],
                stdin=sql,
            )
            or "[]"
        )
        for item in sorted((json.loads(r["settlement"]) for r in res), key=lambda s: s["day"]):
            day = item["day"]
            run_id, computed_at = meta_by_day[day]
            alloc_rows.extend(allocate(by_day[day], item, run_id, computed_at))
            alloc_days.append(day)
    if not alloc_rows:
        return {}
    extra_delete = " AND segment_type = 'plan' AND component IN ('%s', '%s')" % (VARIABLE_COMPONENT, ALL_IN_COMPONENT)
    count = load_replace_fn("unit_cost_daily", alloc_rows, alloc_days, extra_delete=extra_delete)
    sys.stderr.write(
        "  unit_cost_daily: refreshed %d ledger plan allocation rows for %d days\n" % (count, len(alloc_days))
    )
    return {"unit_cost_daily_ledger_allocations": count}


def main() -> None:
    # Only the serial loader needs the lease slot. Independent pulls are read-only.
    if AUTH_MODE == "cloudrun" and os.getenv("FINOPS_PRODUCER_LEASE"):
        os.environ["FINOPS_LOADER_LEASE"] = os.environ["FINOPS_PRODUCER_LEASE"]
    ap = argparse.ArgumentParser()
    ap.add_argument("--derived", default=None, help="required except with --book-only")
    ap.add_argument("--raw", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--settled-through", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--spend-only",
        action="store_true",
        help="load only the spend tables (Mercury, Stripe fees, Modulate modelled, spend_daily, margin_daily), "
        "refresh only the 4 nullable trial columns on existing plan_revenue_daily rows, and re-pin existing "
        "unit_cost_daily ledger_*_total plan allocations (never restating historical MRR or base unit-cost rows)",
    )
    ap.add_argument(
        "--book-only",
        metavar="DATE",
        default=None,
        help="load only that date's plan_revenue_daily rows from the raw Stripe book (the daily job's "
        "first step, so a later failure keeps the day's snapshot); first snapshot wins",
    )
    a = ap.parse_args()
    acct = assert_writer_identity()
    computed_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    snapshot_date = dt.datetime.now(dt.timezone.utc).date().isoformat()
    if a.book_only:
        if a.spend_only:
            raise SystemExit("--book-only and --spend-only are exclusive")
        raw = pathlib.Path(a.raw)
        if not (raw / "stripe_plan_mrr.json").exists():
            raise SystemExit("--book-only: no Stripe book in %s" % raw)
        dates = [dt.date.fromisoformat(a.book_only).isoformat()]
        rows = plan_revenue_rows(raw, dates, a.run_id, computed_at, snapshot_date)
        sys.stderr.write("writer identity: %s | book-only %s: %d rows\n" % (acct, dates[0], len(rows)))
        if a.dry_run:
            sys.stderr.write("dry run: nothing written\n")
            return
        ensure_dataset()
        ensure_table("plan_revenue_daily")
        fill = lambda: update_plan_revenue_trials(raw, ensure_table, bq)  # noqa: E731
        loaded = {"plan_revenue_daily": load_plan_revenue(rows, dates, snapshot_date, bq, load_replace, fill)}
        print(json.dumps({"run_id": a.run_id, "dates": dates, "rows_loaded": loaded}, indent=1))
        return
    if not a.derived:
        ap.error("--derived is required")
    if a.spend_only:
        spend = json.loads((pathlib.Path(a.derived) / "spend_daily.json").read_text())
        tables, dates = {}, list(spend["modelled_window"])
    else:
        tables, dates = build_rows(
            pathlib.Path(a.derived), pathlib.Path(a.raw), a.run_id, computed_at, a.settled_through, snapshot_date
        )
        allocation_dates = plan_dates(tables["unit_cost_daily"])
        if allocation_dates:
            check_date_bound(allocation_dates)
    sys.stderr.write("writer identity: %s | dates: %s\n" % (acct, ", ".join(dates)))
    for t, rows in tables.items():
        sys.stderr.write("  %-26s %d rows\n" % (t, len(rows)))
    if a.dry_run:
        sys.stderr.write("dry run: nothing written\n")
        return
    ensure_dataset()
    loaded = {}
    loaded.update(
        load_mercury.load(
            pathlib.Path(a.raw), a.run_id, computed_at, ensure_table, load_replace, bq, derived=pathlib.Path(a.derived)
        )
    )
    loaded.update(load_stripe_fees(pathlib.Path(a.raw), a.run_id, computed_at, ensure_table, load_replace))
    if not a.spend_only:
        loaded.update(load_vendor_balance(pathlib.Path(a.raw), a.run_id, computed_at, ensure_table, load_replace, bq))
    loaded.update(load_modulate_modelled(pathlib.Path(a.raw), a.run_id, computed_at, ensure_table, load_replace))
    # Always reconcile plan_revenue_daily schema before load_spend_daily replaces margin_daily,
    # even in --spend-only mode when the optional trial artifact is missing or skipped.
    ensure_table("plan_revenue_daily")
    if a.spend_only:
        loaded.update(update_plan_revenue_trials(pathlib.Path(a.raw), ensure_table, bq))
    replaced: set[str] = set()
    loaded.update(
        load_spend_daily(
            pathlib.Path(a.raw),
            pathlib.Path(a.derived),
            a.run_id,
            computed_at,
            ensure_table,
            load_replace,
            replaced=replaced,
        )
    )
    if a.spend_only:
        loaded.update(refresh_settled_plan_allocations(sorted(replaced | set(dates)), bq, load_replace))
    # Publish the discoverable unit-cost total last. Gap-fill checks its run_id
    # against spend's billing rows, so a failed spend load cannot hide a hole.
    for name in ("unit_cost_reconciliation", "plan_revenue_daily", "unit_cost_user_day", "unit_cost_daily"):
        if a.spend_only:
            break
        ensure_table(name)
        rows = tables[name]
        if name == "plan_revenue_daily":
            loaded[name] = load_plan_revenue(
                rows,
                dates,
                snapshot_date,
                bq,
                load_replace,
                lambda: update_plan_revenue_trials(pathlib.Path(a.raw), ensure_table, bq),
            )
            continue
        if name == "unit_cost_daily":
            rows = rows + load_allocations(bq, PROJECT, DATASET, rows, a.run_id, computed_at)
        loaded[name] = load_replace(name, rows, dates)
    if not a.spend_only:
        # This run allocated its own dates above; re-pin the other dates whose spend rows it
        # restated (the Mercury window), or their settlement_revision no longer matches.
        loaded.update(refresh_settled_plan_allocations(sorted(replaced - set(dates)), bq, load_replace))
    print(
        json.dumps(
            {"run_id": a.run_id, "dates": dates, "rows_loaded": loaded, "dataset": "%s.%s" % (PROJECT, DATASET)},
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
