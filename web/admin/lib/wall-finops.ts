import { BigQueryDate } from "@google-cloud/bigquery";
import { getGcpBillingClient } from "@/lib/services/gcp-billing";
import vendorBalanceQuery from "./vendor-balance-query.json";
import {
  readVendorBalanceRows,
  VendorBalanceIdentityMismatch,
} from "./vendor-balance-request.cjs";
import { bigQueryFailure, WallSourceError } from "./wall-source-error";
import {
  spendDailyQuery,
  spendDays,
  type SpendDay,
  type SpendDayRow,
} from "./wall-spend";

/** Every `omi_finops` table the admin reads. The reader identity
 * (`GCP_BILLING_SA_JSON`, omi-admin-billing-ro) holds table-level dataViewer
 * grants, so a new table here needs a grant too (web/admin/docs/tv-mode.md);
 * `admin-finops-grants.test.ts` keeps this list complete. */
export const ADMIN_FINOPS_TABLES = [
  "omi_finops.plan_revenue_daily",
  "omi_finops.unit_cost_daily",
  "omi_finops.unit_cost_reconciliation",
  "omi_finops.mercury_saas_daily",
  "omi_finops.mercury_vendor_spend_daily",
  "omi_finops.mercury_infra_non_gcp_daily",
  "omi_finops.stripe_fee_daily",
  "omi_finops.stt_modulate_modelled_daily",
  "omi_finops.vendor_balance_snapshot",
  "omi_finops.vendor_balance_spend_daily",
  "omi_finops.margin_meter_hourly",
  "omi_finops.spend_daily",
  "omi_finops.spend_daily_gcp_sku",
  // A view (finops job loader, SCA-5490): querying it needs its own grant.
  "omi_finops.margin_daily",
] as const;

/** Aggregate FinOps tables only; no user-level table is read.
 * plan_revenue_daily repeats rows across producer runs: keep the latest
 * computed_at per snapshot_date/plan and select by snapshot_date (the contract's
 * `date` vs `snapshot_date` offset). Known gaps, disclosed on the board: unmapped
 * enterprise prices are dropped; non-USD payers are counted but their MRR is
 * excluded (no implicit FX, `non_usd_paying_subs` marks the figure partial).
 */
export const FINOPS_HISTORY_QUERY = `
WITH revenue AS (
  SELECT FORMAT_DATE('%F', snapshot_date) AS day, plan, mrr_usd, paying_subs,
    MAX(computed_at) OVER (PARTITION BY snapshot_date) AS refreshed,
    MAX(paying_customers) OVER (PARTITION BY snapshot_date) AS paying_customers,
    MAX(non_usd_paying_subs) OVER (PARTITION BY snapshot_date) AS non_usd_paying_subs,
    ROW_NUMBER() OVER (PARTITION BY snapshot_date, plan ORDER BY computed_at DESC) AS rn
  FROM \`based-hardware.omi_finops.plan_revenue_daily\`
  WHERE snapshot_date >= DATE_SUB(@today, INTERVAL @days DAY) AND snapshot_date <= @today
), trial_runs AS (
  SELECT date,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(p), '$.trial_conversion_rate_organic') AS FLOAT64) AS organic_rate,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(p), '$.conversion_rate_month_organic') AS FLOAT64) AS monthly_rate,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(p), '$.conversion_rate_year_organic') AS FLOAT64) AS yearly_rate,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(p), '$.trial_conversion_rate') AS FLOAT64) AS headline_rate,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(p), '$.standard_trialing_subs') AS INT64) AS standard_trials,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(p), '$.long_trialing_subs') AS INT64) AS long_trials,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(p), '$.trialing_subs') AS INT64) AS trialing_subs
  FROM \`based-hardware.omi_finops.plan_revenue_daily\` AS p
  WHERE date >= DATE_SUB(@today, INTERVAL @days DAY) AND date <= @today
  QUALIFY run_id = FIRST_VALUE(run_id) OVER (PARTITION BY date ORDER BY computed_at DESC, run_id DESC)
), trials AS (
  SELECT FORMAT_DATE('%F', date) AS day,
    MAX(organic_rate) AS organic_rate,
    MAX(monthly_rate) AS monthly_rate,
    MAX(yearly_rate) AS yearly_rate,
    MAX(headline_rate) AS headline_rate,
    MAX(standard_trials) AS standard_trials,
    MAX(long_trials) AS long_trials,
    SUM(trialing_subs) AS trialing_subs
  FROM trial_runs
  GROUP BY day
  HAVING organic_rate IS NOT NULL OR headline_rate IS NOT NULL
)
SELECT TO_JSON_STRING(STRUCT(
  ARRAY(SELECT AS STRUCT day, plan, mrr_usd, paying_subs, paying_customers, non_usd_paying_subs, refreshed
        FROM revenue WHERE rn = 1 ORDER BY day) AS mrr,
  ARRAY(SELECT AS STRUCT day, organic_rate, monthly_rate, yearly_rate, headline_rate, standard_trials, long_trials, trialing_subs
        FROM trials ORDER BY day) AS trials
)) AS history`;

/** Same read before the `paying_customers`/`non_usd_paying_subs` columns existed
 * (the daily job adds them on its next run); the wall then falls back to the
 * per-plan item sums and labels the denominator item-based. */
const FINOPS_HISTORY_QUERY_LEGACY = `
WITH revenue AS (
  SELECT FORMAT_DATE('%F', snapshot_date) AS day, plan, mrr_usd, paying_subs,
    MAX(computed_at) OVER (PARTITION BY snapshot_date) AS refreshed,
    ROW_NUMBER() OVER (PARTITION BY snapshot_date, plan ORDER BY computed_at DESC) AS rn
  FROM \`based-hardware.omi_finops.plan_revenue_daily\`
  WHERE snapshot_date >= DATE_SUB(@today, INTERVAL @days DAY) AND snapshot_date <= @today
)
SELECT TO_JSON_STRING(STRUCT(
  ARRAY(SELECT AS STRUCT day, plan, mrr_usd, paying_subs, refreshed
        FROM revenue WHERE rn = 1 ORDER BY day) AS mrr
)) AS history`;

export interface FinopsTrialDay {
  /** Organic standard-trial conversion rate (profit basis 2026-12-18.1), in percent (0..100). */
  organicPct: number | null;
  /** Organic monthly-interval standard-trial conversion rate, in percent (0..100). */
  monthlyPct?: number | null;
  /** Organic yearly-interval standard-trial conversion rate, in percent (0..100). */
  yearlyPct?: number | null;
  /** Headline standard-trial conversion rate (incl. $0 coupon trials), in percent (0..100). */
  headlinePct: number | null;
  /** Active standard trials (<=31d) at end of settled UTC day. */
  standardTrials: number | null;
  /** Active long trials (>31d) at end of settled UTC day. */
  longTrials: number | null;
  /** Total active trialing subscriptions across plans. */
  trialingSubs: number | null;
}

export interface FinopsHistory {
  /** snapshot_date → plan → monthly USD. */
  mrr: Record<string, Record<string, number>>;
  /** snapshot_date → total paying subscriptions (trialing excluded). */
  paying: Record<string, number>;
  /** snapshot_date → distinct paying customers (repeated book-wide count).
   * Empty when the table predates the column; the wall falls back to `paying`. */
  payingCustomers: Record<string, number>;
  /** snapshot_date → paying customers whose price is not USD (MRR partial). */
  nonUsdPaying: Record<string, number>;
  /** snapshot_date → producer computed_at, the book's own as-of watermark. */
  refreshed: Record<string, string>;
  /** Settled UTC date → rolling 60d standard-trial conversion rates & counts. */
  trialConversion?: Record<string, FinopsTrialDay>;
  /** Day → the snapshot_date whose book `mrr` repeats on it (`carryBookGaps`).
   * Only `mrr` is carried; the counts and `refreshed` stay real snapshots. */
  carriedFrom?: Record<string, string>;
}

/** Longest run of missing snapshot days the board bridges with the book before it. */
export const BOOK_CARRY_MAX_DAYS = 3;
/** A gap whose two bounding books differ by more than this stays a gap: the
 * book moved for real across it, and a flat carry would hide that move. */
export const BOOK_CARRY_MAX_MOVE = 0.03;

const dayAfter = (day: string, n = 1) =>
  new Date(Date.parse(`${day}T00:00:00Z`) + n * 86_400_000)
    .toISOString()
    .slice(0, 10);
const bookTotal = (plans: Record<string, number>) =>
  Object.values(plans).reduce((s, v) => s + v, 0);

/** MRR is a stock, and a snapshot_date is missing only because that day's
 * producer run failed (the next run gap-fills the settled dates under its own
 * snapshot_date). So a run of at most BOOK_CARRY_MAX_DAYS missing days BETWEEN
 * two snapshots repeats the earlier book, marked in `carriedFrom`. Never past
 * the latest snapshot, never across a longer hole (2026-10-07..11-07 has no
 * book), and never when the bounding books differ by more than
 * BOOK_CARRY_MAX_MOVE. */
export function carryBookGaps(history: FinopsHistory): FinopsHistory {
  const days = Object.keys(history.mrr).sort();
  const carriedFrom: Record<string, string> = {};
  for (let i = 1; i < days.length; i++) {
    const before = days[i - 1];
    const after = days[i];
    const missing: string[] = [];
    for (let d = dayAfter(before); d < after; d = dayAfter(d)) missing.push(d);
    if (!missing.length || missing.length > BOOK_CARRY_MAX_DAYS) continue;
    const a = bookTotal(history.mrr[before]);
    const b = bookTotal(history.mrr[after]);
    if (!(a > 0) || Math.abs(b - a) / a > BOOK_CARRY_MAX_MOVE) continue;
    for (const d of missing) {
      history.mrr[d] = { ...history.mrr[before] };
      carriedFrom[d] = before;
    }
  }
  history.carriedFrom = carriedFrom;
  return history;
}

export async function fetchFinopsHistory(
  today: string,
  days = 200
): Promise<FinopsHistory> {
  const bq = getGcpBillingClient();
  if (!bq) throw new WallSourceError("FinOps BigQuery client unavailable");
  let rows: { history: string }[];
  let history: FinopsHistory;
  try {
    [rows] = await bq.query({
      query: FINOPS_HISTORY_QUERY,
      params: { today: new BigQueryDate(today), days },
      maximumBytesBilled: String(100 * 1024 * 1024),
      jobTimeoutMs: 30_000,
    });
    history = parseFinopsHistory(rows[0]?.history || "{}");
  } catch {
    try {
      [rows] = await bq.query({
        query: FINOPS_HISTORY_QUERY_LEGACY,
        params: { today: new BigQueryDate(today), days },
        maximumBytesBilled: String(100 * 1024 * 1024),
        jobTimeoutMs: 30_000,
      });
      history = parseFinopsHistory(rows[0]?.history || "{}");
    } catch {
      throw new WallSourceError("FinOps aggregate query failed", true);
    }
  }
  return history;
}

export function parseFinopsHistory(json: string): FinopsHistory {
  const parsed = JSON.parse(json) as {
    mrr?: {
      day: string;
      plan: string;
      mrr_usd: number;
      paying_subs: number;
      paying_customers?: number | null;
      non_usd_paying_subs?: number | null;
      refreshed: string;
    }[];
    trials?: {
      day: string;
      organic_rate?: number | null;
      monthly_rate?: number | null;
      yearly_rate?: number | null;
      headline_rate?: number | null;
      standard_trials?: number | null;
      long_trials?: number | null;
      trialing_subs?: number | null;
    }[];
  };
  const history: FinopsHistory = {
    mrr: {},
    paying: {},
    payingCustomers: {},
    nonUsdPaying: {},
    refreshed: {},
  };
  for (const r of parsed.mrr || []) {
    (history.mrr[r.day] ||= {})[r.plan] = Number(r.mrr_usd);
    history.paying[r.day] =
      (history.paying[r.day] || 0) + Number(r.paying_subs);
    // Book-wide counts repeat on every plan row: take, do not sum.
    if (r.paying_customers != null)
      history.payingCustomers[r.day] = Number(r.paying_customers);
    if (r.non_usd_paying_subs != null)
      history.nonUsdPaying[r.day] = Number(r.non_usd_paying_subs);
    const t = Date.parse(r.refreshed);
    history.refreshed[r.day] = Number.isFinite(t)
      ? new Date(t).toISOString()
      : r.refreshed;
  }
  const pct = (v: unknown) => {
    if (v == null) return null;
    const n = Number(v);
    return Number.isFinite(n) ? Math.round(n * 1000) / 10 : null;
  };
  const count = (v: unknown) => {
    if (v == null) return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  };
  if (parsed.trials?.length) {
    const trialConversion: Record<string, FinopsTrialDay> = {};
    for (const r of parsed.trials) {
      if (!r.day) continue;
      const organicPct = pct(r.organic_rate);
      const headlinePct = pct(r.headline_rate);
      if (organicPct == null && headlinePct == null) continue;
      trialConversion[r.day] = {
        organicPct,
        monthlyPct: pct(r.monthly_rate),
        yearlyPct: pct(r.yearly_rate),
        headlinePct,
        standardTrials: count(r.standard_trials),
        longTrials: count(r.long_trials),
        trialingSubs: count(r.trialing_subs),
      };
    }
    if (Object.keys(trialConversion).length)
      history.trialConversion = trialConversion;
  }
  return carryBookGaps(history);
}

/** FinOps plan cost by day: the latest run's `fully_loaded` and `variable_total`
 * plan rows (USD and cost-active user-days) from `unit_cost_daily`, per-vendor
 * measured STT lines (provider-specific, never collapsed: Soniox and Deepgram
 * stay separate so each provider combines with its own cash), Mercury SaaS
 * aggregates (complete inputs; an annual-history gap keeps the amortized value
 * but labels the day partial with the producer's reason — until the ledger
 * covers 12 months the run rate cannot be called complete), and Mercury
 * STT-vendor cash by vendor (Modulate has no usage feed; Soniox/Deepgram cash
 * is a cross-check that must not be stacked on their measured usage). Each
 * source keeps its own latest run so a vendor line never hides plan rows.
 * Incomplete or older-than-3-day Mercury rows are omitted and the TV keeps its
 * dated estimate.
 */
export const FINOPS_PLAN_COST_QUERY = `
WITH runs AS (
  SELECT date, segment_type, segment, component, usd, users, inputs_settled,
    DENSE_RANK() OVER (PARTITION BY date, segment_type ORDER BY computed_at DESC, run_id DESC) AS rk
  FROM \`based-hardware.omi_finops.unit_cost_daily\`
  WHERE date >= DATE_SUB(@today, INTERVAL @days DAY) AND date <= @today
    AND ((segment_type = 'plan' AND component IN ('fully_loaded', 'variable_total'))
      OR (segment_type = 'total' AND REGEXP_CONTAINS(component, r'^stt_[a-z]+_measured$')))
), mercury AS (
  SELECT date, amount_usd,
    annual_history_complete AS annual_complete,
    annual_history_reason AS annual_reason,
    ROW_NUMBER() OVER (PARTITION BY date ORDER BY computed_at DESC, run_id DESC) AS rk
  FROM \`based-hardware.omi_finops.mercury_saas_daily\`
  WHERE date >= DATE_SUB(@today, INTERVAL @days DAY) AND date <= @today
    AND inputs_complete = TRUE
    AND computed_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 3 DAY)
), mercury_stt AS (
  SELECT date, vendor, amount_usd,
    ROW_NUMBER() OVER (PARTITION BY date, vendor ORDER BY computed_at DESC, run_id DESC) AS rk
  FROM \`based-hardware.omi_finops.mercury_vendor_spend_daily\`
  WHERE date >= DATE_SUB(@today, INTERVAL @days DAY) AND date <= @today
    AND category = 'stt_vendor'
)
SELECT TO_JSON_STRING(STRUCT(
  ARRAY(SELECT AS STRUCT FORMAT_DATE('%F', date) AS day, segment AS plan,
          SUM(IF(component = 'fully_loaded', usd, NULL)) AS usd,
          SUM(IF(component = 'fully_loaded', users, NULL)) AS users,
          SUM(IF(component = 'variable_total', usd, NULL)) AS varUsd,
          SUM(IF(component = 'variable_total', users, NULL)) AS varUsers,
          ANY_VALUE(inputs_settled) AS settled
        FROM runs WHERE rk = 1 AND segment_type = 'plan' GROUP BY day, plan ORDER BY day, plan) AS plans,
  ARRAY(SELECT AS STRUCT FORMAT_DATE('%F', date) AS day, component, SUM(usd) AS usd
        FROM runs WHERE rk = 1 AND segment_type = 'total' GROUP BY day, component ORDER BY day, component) AS stt,
  ARRAY(SELECT AS STRUCT FORMAT_DATE('%F', date) AS day, amount_usd AS usd, IFNULL(annual_complete, FALSE) AS annual_complete, IFNULL(annual_reason, '') AS annual_reason
        FROM mercury WHERE rk = 1 ORDER BY day) AS saas,
  ARRAY(SELECT AS STRUCT FORMAT_DATE('%F', date) AS day, vendor,
          amount_usd AS usd
        FROM mercury_stt WHERE rk = 1 ORDER BY day, vendor) AS sttCash
)) AS history`;

export interface PlanCostHistory {
  /** date → FinOps plan segment → fully-loaded and variable USD with
   * cost-active user-days. Only days whose inputs are settled; an unsettled
   * day is absent. */
  plans: Record<
    string,
    Record<
      string,
      { usd: number; users: number; varUsd: number; varUsers: number }
    >
  >;
  /** date → measured STT vendor → USD (`stt_<vendor>_measured`), kept
   * provider-specific (soniox / deepgram / …) so vendors never collapse. */
  sttMeasured: Record<string, Record<string, number>>;
  /** date → complete, fresh Mercury SaaS USD; explicit zeroes are retained.
   * A day whose annual history is incomplete keeps its amortized value here and
   * is listed in `saasAnnualPartial` with the producer's reason — the run rate
   * stays measured but is labelled partial, never complete, until the ledger
   * covers 12 months. */
  saasMeasured: Record<string, number>;
  /** Mercury SaaS days labelled partial: day → producer reason
   * (`history_under_12_months` or `uncategorized_above_threshold`). */
  saasAnnualPartial: Record<string, string>;
  /** date → Mercury STT-vendor cash by vendor (soniox/deepgram/modulate). */
  sttCash: Record<string, Record<string, number>>;
}

export async function fetchPlanCostHistory(
  today: string,
  days = 40
): Promise<PlanCostHistory> {
  const bq = getGcpBillingClient();
  if (!bq) throw new WallSourceError("FinOps BigQuery client unavailable");
  let rows: { history: string }[];
  try {
    [rows] = await bq.query({
      query: FINOPS_PLAN_COST_QUERY,
      params: { today: new BigQueryDate(today), days },
      maximumBytesBilled: String(100 * 1024 * 1024),
      jobTimeoutMs: 30_000,
    });
  } catch (error) {
    throw bigQueryFailure(
      error,
      [
        "omi_finops.unit_cost_daily",
        "omi_finops.mercury_saas_daily",
        "omi_finops.mercury_vendor_spend_daily",
      ],
      "FinOps plan cost query failed",
      true
    );
  }
  return parsePlanCost(rows[0]?.history || "{}");
}

export function parsePlanCost(json: string): PlanCostHistory {
  const parsed = JSON.parse(json) as {
    plans?: {
      day: string;
      plan: string;
      usd: number;
      users: number;
      varUsd: number | null;
      varUsers: number | null;
      settled: boolean | null;
    }[];
    stt?: { day: string; component: string; usd: number }[];
    saas?: {
      day: string;
      usd: number;
      annual_complete?: boolean | null;
      annual_reason?: string | null;
    }[];
    sttCash?: { day: string; vendor: string; usd: number }[];
  };
  const unsettled = new Set(
    (parsed.plans || []).filter((r) => r.settled === false).map((r) => r.day)
  );
  const history: PlanCostHistory = {
    plans: {},
    sttMeasured: {},
    saasMeasured: {},
    saasAnnualPartial: {},
    sttCash: {},
  };
  for (const r of parsed.plans || []) {
    if (unsettled.has(r.day)) continue;
    history.plans[r.day] ||= {};
    history.plans[r.day][r.plan] = {
      usd: Number(r.usd),
      users: Number(r.users),
      varUsd: Number(r.varUsd ?? 0),
      varUsers: Number(r.varUsers ?? 0),
    };
  }
  // `stt_soniox_measured` -> soniox: the vendor key of the per-provider line.
  for (const r of parsed.stt || []) {
    const vendor = r.component.replace(/^stt_/, "").replace(/_measured$/, "");
    (history.sttMeasured[r.day] ||= {})[vendor] =
      (history.sttMeasured[r.day]?.[vendor] || 0) + Number(r.usd);
  }
  for (const r of parsed.saas || []) {
    // inputs_complete already gated the query; an annual-history gap keeps the
    // amortized value (measured, best run rate) and labels the day partial.
    history.saasMeasured[r.day] = Number(r.usd);
    if (r.annual_complete === false) {
      history.saasAnnualPartial[r.day] =
        r.annual_reason || "history_under_12_months";
    }
  }
  for (const r of parsed.sttCash || [])
    (history.sttCash[r.day] ||= {})[r.vendor] = Number(r.usd);
  return history;
}

/** Cost frames the health wall renders (`healthFrames` slices its daily
 * backbone to this many days). */
export const HEALTH_COST_DAYS = 60;

/** The health frames end at the D−2 cutoff, so their oldest rendered day is
 * today−61. Both the fee and the infra history reads below default to a
 * window covering every rendered day plus one spare: a Mercury stripe_fees
 * cash day outside the infra read is silently dropped from the wall when the
 * measured fee line is dark (Luna r2 P2), and a fee day outside the fee read
 * would hand its day to that cash fallback for no reason. */
const HEALTH_HISTORY_DAYS = HEALTH_COST_DAYS + 2;

/** Measured Stripe processing fees, read from the FinOps table the producer
 * creates on its first successful balance-transaction pull. Until the finops
 * Stripe key gains read scope for `GET /v1/balance_transactions`, the table
 * does not exist: that is an unavailable line reported on the wall, never an
 * estimate (David 2026-10-22). Kept out of the plan-cost query so a missing
 * table can never fail the plan/STT/SaaS read.
 * `foreign_transaction_count` is carried alongside: those rows sit in a
 * non-USD balance and carry no conversion data of their own, so their fees are
 * NOT in `fee_usd` — the wall labels the line partial rather than calling the
 * USD figure complete.
 */
export const FINOPS_STRIPE_FEE_QUERY = `
SELECT FORMAT_DATE('%F', date) AS day, fee_usd, foreign_transaction_count
FROM \`based-hardware.omi_finops.stripe_fee_daily\`
WHERE date >= DATE_SUB(@today, INTERVAL @days DAY) AND date <= @today
ORDER BY day`;

export interface StripeFeeHistory {
  /** date → measured net fee USD (USD rows only). */
  fees: Record<string, number>;
  /** date → balance transactions held in a non-USD currency that day. */
  foreign: Record<string, number>;
}

export async function fetchStripeFeeHistory(
  today: string,
  days = HEALTH_HISTORY_DAYS
): Promise<StripeFeeHistory> {
  const bq = getGcpBillingClient();
  if (!bq) throw new WallSourceError("FinOps BigQuery client unavailable");
  let rows: {
    day: string;
    fee_usd: string | number;
    foreign_transaction_count: string | number;
  }[];
  try {
    [rows] = await bq.query({
      query: FINOPS_STRIPE_FEE_QUERY,
      params: { today: new BigQueryDate(today), days },
      maximumBytesBilled: String(10 * 1024 * 1024),
      jobTimeoutMs: 30_000,
    });
  } catch (error) {
    // NUMERIC arrives as a string; both parse. Missing table = unavailable line.
    throw bigQueryFailure(
      error,
      ["omi_finops.stripe_fee_daily"],
      "Stripe fees unavailable (finops key lacks balance-transaction read scope)"
    );
  }
  const history: StripeFeeHistory = { fees: {}, foreign: {} };
  for (const r of rows) {
    history.fees[r.day] = Number(r.fee_usd);
    history.foreign[r.day] = Number(r.foreign_transaction_count ?? 0);
  }
  return history;
}

/** Mercury non-GCP infra run rate (Modal, AWS, Runpod, …), produced by the
 * daily FinOps job with the same cadence treatment as the SaaS run rate:
 * yearly and one-off charges amortize ÷12 (the one-off ambiguity is labelled
 * `estimated` on the producer via `annual_estimated_usd`). Kept out of the
 * plan-cost query so a dark table — it stays dark until the first load after
 * the table ships — can never fail the plan/STT/SaaS read; it is an
 * unavailable line like the fee table, never a guess.
 * `stripe_fees_usd` is the run rate of the Mercury `stripe_fees` vendor the
 * producer keeps OUT of `amount_usd` (that money is the measured fee line's);
 * the cost stack adds it back to infra only on a day the measured fee line is
 * unavailable, so the cash is never counted twice and never dropped from both.
 * The table is created whole with this column (#23356); a live table that
 * predates it fails this read, which degrades to the labelled dated fallback.
 */
export const FINOPS_INFRA_QUERY = `
WITH infra AS (
  SELECT date, amount_usd,
    IFNULL(stripe_fees_usd, 0) AS stripe_fees_usd,
    annual_history_complete AS annual_complete,
    annual_history_reason AS annual_reason,
    ROW_NUMBER() OVER (PARTITION BY date ORDER BY computed_at DESC, run_id DESC) AS rk
  FROM \`based-hardware.omi_finops.mercury_infra_non_gcp_daily\`
  WHERE date >= DATE_SUB(@today, INTERVAL @days DAY) AND date <= @today
    AND inputs_complete = TRUE
    AND computed_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 3 DAY)
)
SELECT TO_JSON_STRING(STRUCT(
  ARRAY(SELECT AS STRUCT FORMAT_DATE('%F', date) AS day, amount_usd AS usd, stripe_fees_usd,
          IFNULL(annual_complete, FALSE) AS annual_complete, IFNULL(annual_reason, '') AS annual_reason
        FROM infra WHERE rk = 1 ORDER BY day) AS infra
)) AS history`;

export interface InfraHistory {
  /** date → complete, fresh Mercury non-GCP infra run-rate USD; explicit
   * zeroes are retained. A day whose annual history is incomplete keeps its
   * amortized value and lands in `infraAnnualPartial` with the producer's
   * reason — the cost stack then floors it at the dated fallback (a partial
   * run rate cannot see annual bills posted before the ledger starts). */
  infraMeasured: Record<string, number>;
  /** infra run-rate days labelled partial: day → producer reason
   * (`history_under_12_months` or `uncategorized_above_threshold`). */
  infraAnnualPartial: Record<string, string>;
  /** date → run rate of the Mercury `stripe_fees` cash the producer excluded
   * from `infraMeasured`; counted on the infra line only when the measured
   * Stripe fee line is unavailable for that day. */
  infraStripeFeesCash: Record<string, number>;
}

export async function fetchInfraHistory(
  today: string,
  days = HEALTH_HISTORY_DAYS
): Promise<InfraHistory> {
  const bq = getGcpBillingClient();
  if (!bq) throw new WallSourceError("FinOps BigQuery client unavailable");
  let rows: { history: string }[];
  try {
    [rows] = await bq.query({
      query: FINOPS_INFRA_QUERY,
      params: { today: new BigQueryDate(today), days },
      maximumBytesBilled: String(10 * 1024 * 1024),
      jobTimeoutMs: 30_000,
    });
  } catch (error) {
    throw bigQueryFailure(
      error,
      ["omi_finops.mercury_infra_non_gcp_daily"],
      "Infra (non-GCP) run rate unavailable (mercury_infra_non_gcp_daily dark: table not created yet or the daily job is stale)"
    );
  }
  return parseInfra(rows[0]?.history || "{}");
}

export function parseInfra(json: string): InfraHistory {
  const parsed = JSON.parse(json) as {
    infra?: {
      day: string;
      usd: number;
      stripe_fees_usd?: number | string | null;
      annual_complete?: boolean | null;
      annual_reason?: string | null;
    }[];
  };
  const history: InfraHistory = {
    infraMeasured: {},
    infraAnnualPartial: {},
    infraStripeFeesCash: {},
  };
  for (const r of parsed.infra || []) {
    history.infraMeasured[r.day] = Number(r.usd);
    // NUMERIC arrives as a string; an absent column (older row) is no cash.
    history.infraStripeFeesCash[r.day] = Number(r.stripe_fees_usd ?? 0);
    if (r.annual_complete === false) {
      history.infraAnnualPartial[r.day] =
        r.annual_reason || "history_under_12_months";
    }
  }
  return history;
}

/** Soniox measured day-rate, derived on the producer from prepaid-balance
 * snapshots (`vendor_balance_snapshot` → `vendor_balance_spend_daily`): the
 * organization key has no usage/invoice API, only the balance endpoint, so
 * consecutive-snapshot deltas ARE the daily spend. A `usd` of null is a
 * baseline-reset day (unmeasured, flagged); `gap_spread` days carry an
 * even-spread assumption. Kept out of the plan-cost query so a dark table
 * (org key unmounted before the first snapshot) can never fail the
 * plan/STT/SaaS read — it is an unavailable line, like the fee table.
 */
export const FINOPS_VENDOR_BALANCE_QUERY =
  vendorBalanceQuery.configuration.query.query.join("\n");

export interface VendorBalanceHistory {
  /** Total snapshots stored (the producer writes one per successful day). */
  snapshots: number;
  /** Latest snapshot timestamp (producer clock), shown as the as-of date. */
  latestTs: string | null;
  /** UTC day of the latest snapshot. */
  asOf: string | null;
  /** date → measured daily USD; null = flagged baseline-reset day. */
  spend: Record<string, number | null>;
  /** date → producer flag ('' normal, 'gap_spread', 'baseline_reset'). */
  flags: Record<string, string>;
  /** Set when the vendor-balance tables are not created yet: the leg completes
   * dark with this reason instead of failing. */
  dark?: string;
}

/** Shown on the Soniox line while the vendor-balance tables do not exist. */
export const VENDOR_BALANCE_DARK_REASON =
  "Soniox balance not tracked (org key off)";

export function darkVendorBalance(): VendorBalanceHistory {
  return {
    snapshots: 0,
    latestTs: null,
    asOf: null,
    spend: {},
    flags: {},
    dark: VENDOR_BALANCE_DARK_REASON,
  };
}

/** True only for the not-created-yet 404 on a vendor-balance table, as
 * bigQueryFailure classifies it. Grants (403) and other errors stay errors. */
export function isVendorBalanceDark(failure: WallSourceError): boolean {
  return /\(table not created yet\)$/.test(failure.message);
}

const VENDOR_BALANCE_CAP =
  vendorBalanceQuery.configuration.query.maximumBytesBilled;

export async function fetchVendorBalanceHistory(
  today: string,
  days?: number
): Promise<VendorBalanceHistory> {
  const bq = getGcpBillingClient();
  if (!bq) throw vendorBalanceFailure("credential_unavailable");
  let rows: { history: string }[];
  try {
    // The production reader must use the project and identity in the contract.
    // Local development can continue using its explicitly configured ADC.
    const enforceIdentity =
      process.env.K_SERVICE === "omi-admin-dashboard" &&
      Boolean(process.env.GCP_BILLING_SA_JSON);
    rows = await readVendorBalanceRows(bq, vendorBalanceQuery, today, {
      days,
      enforceIdentity,
    });
  } catch (error) {
    if (error instanceof VendorBalanceIdentityMismatch)
      throw vendorBalanceFailure("identity_mismatch");
    const input = error as {
      message?: string;
      errors?: { message?: string }[];
    } | null;
    if (
      [
        input?.message,
        ...(input?.errors ?? []).map((item) => item.message),
      ].some(
        (message) =>
          typeof message === "string" &&
          /^Query exceeded limit for bytes billed:/i.test(message.trim())
      )
    )
      throw vendorBalanceFailure("billed_bytes_cap");
    const failure = bigQueryFailure(
      error,
      [
        "omi_finops.vendor_balance_snapshot",
        "omi_finops.vendor_balance_spend_daily",
      ],
      "unrelated"
    );
    if (isVendorBalanceDark(failure)) {
      return {
        ...darkVendorBalance(),
        dark: vendorBalanceFailure("missing_table").message,
      };
    }
    throw vendorBalanceFailure(
      failure.message === "unrelated" ? "query_failed" : "access_denied"
    );
  }
  return parseVendorBalance(rows[0]?.history || "{}");
}

function vendorBalanceFailure(
  category:
    | "billed_bytes_cap"
    | "access_denied"
    | "query_failed"
    | "identity_mismatch"
    | "credential_unavailable"
    | "missing_table"
): WallSourceError {
  return new WallSourceError(
    `Soniox vendorBalance ${category} (maximumBytesBilled=${VENDOR_BALANCE_CAP})`
  );
}

/** Settled daily spend (`omi_finops.spend_daily`) over `days` days ending on
 * `today`. A table that is not created yet reads as no rows, so the Soniox
 * line shows "no data yet" instead of failing the leg; other errors throw. */
export async function fetchSpendDays(
  today: string,
  days = HEALTH_HISTORY_DAYS
): Promise<SpendDay[]> {
  const bq = getGcpBillingClient();
  if (!bq) throw new WallSourceError("FinOps BigQuery client unavailable");
  let rows: SpendDayRow[];
  try {
    [rows] = await bq.query({
      query: spendDailyQuery(today, days),
      maximumBytesBilled: String(10 * 1024 * 1024),
      jobTimeoutMs: 30_000,
    });
  } catch (error) {
    const failure = bigQueryFailure(
      error,
      ["omi_finops.spend_daily"],
      "Settled spend ledger unavailable (spend_daily unreadable)"
    );
    if (isVendorBalanceDark(failure)) return [];
    throw failure;
  }
  return spendDays(rows);
}

export function parseVendorBalance(json: string): VendorBalanceHistory {
  const parsed = JSON.parse(json) as {
    spend?: { day: string; usd: number | null; flag: string | null }[];
    snapshots?: number;
    latest_ts?: string | null;
    as_of?: string | null;
  };
  const history: VendorBalanceHistory = {
    snapshots: Number(parsed.snapshots ?? 0),
    latestTs: parsed.latest_ts ?? null,
    asOf: parsed.as_of ?? null,
    spend: {},
    flags: {},
  };
  for (const r of parsed.spend || []) {
    history.spend[r.day] = r.usd == null ? null : Number(r.usd);
    if (r.flag) history.flags[r.day] = r.flag;
  }
  return history;
}

/** Modelled Modulate STT cost: measured Prometheus audio seconds × the
 * committed rate-card price (producer table `stt_modulate_modelled_daily`).
 * Modulate has no usage/balance API, so this line is never measured; the
 * monthly Mercury cash reconciliation (wall side) shows the variance.
 */
export const FINOPS_MODULATE_MODELLED_QUERY = `
SELECT FORMAT_DATE('%F', date) AS day, audio_seconds, usd, price_usd_per_hour,
  FORMAT_DATE('%F', price_as_of) AS price_as_of
FROM \`based-hardware.omi_finops.stt_modulate_modelled_daily\`
WHERE date >= DATE_SUB(@today, INTERVAL @days DAY) AND date <= @today
ORDER BY day`;

export interface ModulateModelledDay {
  usd: number;
  seconds: number;
  pricePerHour: number;
  priceAsOf: string;
}

export async function fetchModulateModelled(
  today: string,
  /** Same window as the vendor-balance read: every margin sparkline day. */
  days = HEALTH_HISTORY_DAYS
): Promise<{
  byDay: Record<string, ModulateModelledDay>;
  price: number | null;
  priceAsOf: string | null;
}> {
  const bq = getGcpBillingClient();
  if (!bq) throw new WallSourceError("FinOps BigQuery client unavailable");
  let rows: {
    day: string;
    audio_seconds: string | number;
    usd: string | number;
    price_usd_per_hour: string | number;
    price_as_of: string;
  }[];
  try {
    [rows] = await bq.query({
      query: FINOPS_MODULATE_MODELLED_QUERY,
      params: { today: new BigQueryDate(today), days },
      maximumBytesBilled: String(10 * 1024 * 1024),
      jobTimeoutMs: 30_000,
    });
  } catch (error) {
    throw bigQueryFailure(
      error,
      ["omi_finops.stt_modulate_modelled_daily"],
      "Modulate modelled STT unavailable (Prometheus series or committed price missing)"
    );
  }
  const byDay: Record<string, ModulateModelledDay> = {};
  let price: number | null = null;
  let priceAsOf: string | null = null;
  for (const r of rows) {
    byDay[r.day] = {
      usd: Number(r.usd),
      seconds: Number(r.audio_seconds),
      pricePerHour: Number(r.price_usd_per_hour),
      priceAsOf: r.price_as_of,
    };
    price = Number(r.price_usd_per_hour);
    priceAsOf = r.price_as_of;
  }
  return { byDay, price, priceAsOf };
}

/** The margin meter's newest hourly row (a null margin in the newest row is
 * "no value", never an older row's number) (`omi_finops.margin_meter_hourly`,
 * written by the meter's publisher; the board's read grant is
 * omi-admin-billing-ro dataViewer). Legacy rollback only (OMI_TV_COST_SOURCE=legacy):
 * it was the live headline for Variable margin (David 2026-11-13); ledger mode does not
 * read it, and the Software profit tile headlines profit basis 2026-12-18.1. Read directly, never through the per-day leg store:
 * the row is hourly. Any failure is null, never a guess. */
export interface MeterTile {
  /** ISO timestamp of the row's hour. */
  asOf: string;
  variableMarginPct: number;
  basisVersion: string | null;
}

export const METER_TILE_QUERY = `
SELECT FORMAT_TIMESTAMP('%FT%TZ', as_of) AS as_of, variable_margin_pct, basis_version
FROM \`based-hardware.omi_finops.margin_meter_hourly\`
ORDER BY as_of DESC
LIMIT 1`;

export function parseMeterTile(
  rows: {
    as_of?: unknown;
    variable_margin_pct?: unknown;
    basis_version?: unknown;
  }[]
): MeterTile | null {
  const row = rows[0];
  if (!row) return null;
  const asOf = typeof row.as_of === "string" ? row.as_of : null;
  // Number(null) is 0: a missing margin must not become a real 0%.
  const raw = row.variable_margin_pct;
  const pct =
    typeof raw === "number"
      ? raw
      : typeof raw === "string" && raw.trim() !== ""
      ? Number(raw)
      : NaN;
  if (!asOf || !Number.isFinite(Date.parse(asOf)) || !Number.isFinite(pct))
    return null;
  return {
    asOf,
    variableMarginPct: pct,
    basisVersion:
      typeof row.basis_version === "string" ? row.basis_version : null,
  };
}

export async function fetchMeterTile(): Promise<MeterTile | null> {
  try {
    const bq = getGcpBillingClient();
    if (!bq) return null;
    const [rows] = await bq.query({
      query: METER_TILE_QUERY,
      maximumBytesBilled: String(10 * 1024 * 1024),
      jobTimeoutMs: 30_000,
    });
    return parseMeterTile(rows as Parameters<typeof parseMeterTile>[0]);
  } catch {
    return null;
  }
}
