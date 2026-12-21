import { BigQueryDate } from "@google-cloud/bigquery";
import { getGcpBillingClient } from "@/lib/services/gcp-billing";
import { bigQueryFailure, WallSourceError } from "@/lib/wall-source-error";

/**
 * Reader for the one margin ledger (SCA-5490, line membership basis 2026-11-28.1):
 * the TV's cost chart and Software profit tile (headline profit basis 2026-12-18.1
 * from 2026-12-19, David Zhang) read `omi_finops.spend_daily` and the
 * `omi_finops.margin_daily` view the finops job's loader creates, instead of
 * re-deriving cost from the billing export, vendor APIs and dated constants.
 *
 * Read rule (ledger contract, always): `status != 'provisional'` and, per
 * (date, source), only the newest run. Rows are summed per (date, line, flags)
 * so a consumer sees one value per line with its flags, basis and status.
 * Aggregate tables only: no user identifier is read.
 */

/** The ledger basis the TV renders; a day on any other basis is a gap. */
export const LEDGER_BASIS = "2026-11-28.1";
/** Settled days read: the 60-day cost chart plus the 30-day cost-per-user
 * windows' lead-in (36 + 30), with a spare. */
export const LEDGER_READ_DAYS = 70;

const WINDOW = `date BETWEEN DATE_SUB(@today, INTERVAL @days DAY) AND DATE_SUB(@today, INTERVAL 1 DAY)`;
const PLAN_WINDOW = `date BETWEEN DATE_SUB(@today, INTERVAL 34 DAY) AND DATE_SUB(@today, INTERVAL 1 DAY)`;

/**
 * ONE statement, so the line rows and margin_daily's totals come from the same
 * table snapshot: two jobs could straddle a producer load and stack one run's
 * lines against another run's totals. BigQuery reads all tables in a statement
 * from one snapshot. The revision hashes the selected accounting rows and
 * plan MRR. Mercury can rewrite an identical row under a new run ID without
 * invalidating the allocation.
 */
export const LEDGER_QUERY = `
WITH latest AS (
  SELECT date, line, source, status, usd, in_all_in, in_margin_basis, basis_class, basis_version
  FROM \`based-hardware.omi_finops.spend_daily\`
  WHERE ${WINDOW}
    AND status != 'provisional'
  QUALIFY run_id = FIRST_VALUE(run_id) OVER (
    PARTITION BY date, source ORDER BY computed_at DESC, run_id DESC)
), book AS (
  SELECT date, plan, mrr_usd
  FROM \`based-hardware.omi_finops.plan_revenue_daily\`
  WHERE ${PLAN_WINDOW}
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
), plan_rows AS (
  -- These nullable fields may not exist yet in a reader-first rollout.
  SELECT date, segment, component, usd, run_id, inputs_settled,
    JSON_VALUE(TO_JSON_STRING(unit), '$.basis_version') AS basis_version,
    JSON_VALUE(TO_JSON_STRING(unit), '$.settlement_revision') AS revision
  FROM \`based-hardware.omi_finops.unit_cost_daily\` AS unit
  WHERE ${PLAN_WINDOW} AND segment_type = 'plan'
  QUALIFY DENSE_RANK() OVER (
    PARTITION BY date ORDER BY computed_at DESC, run_id DESC) = 1
), plan_segments AS (
  SELECT DISTINCT date, segment FROM plan_rows WHERE component = 'variable_total'
  UNION DISTINCT SELECT date, plan FROM book
  UNION DISTINCT SELECT date, 'unattributed' FROM plan_rows
), lines AS (
  SELECT FORMAT_DATE('%F', date) AS day, line, in_all_in, in_margin_basis, basis_class,
    SUM(usd) AS usd,
    STRING_AGG(DISTINCT IFNULL(basis_version, 'none'), ',' ORDER BY IFNULL(basis_version, 'none')) AS basis_version,
    STRING_AGG(DISTINCT source, ',' ORDER BY source) AS source,
    STRING_AGG(DISTINCT status, ',' ORDER BY status) AS status,
    COUNT(*) AS n_rows
  FROM latest
  GROUP BY day, line, in_all_in, in_margin_basis, basis_class
), margin AS (
  SELECT FORMAT_DATE('%F', date) AS day, basis_version, current_basis, complete,
    variable_usd, all_in_usd, memo_usd, mrr_usd, revenue_day_usd,
    CAST(ROUND(CAST(variable_usd AS NUMERIC) * 100) AS INT64) AS variable_cents,
    CAST(ROUND(CAST(all_in_usd AS NUMERIC) * 100) AS INT64) AS all_in_cents,
    variable_margin_pct, all_in_margin_pct,
    variable_usd_7d, all_in_usd_7d, revenue_day_usd_7d,
    variable_margin_pct_7d, all_in_margin_pct_7d,
    -- Option A fields (reader-first safe against older margin_daily view revisions).
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.fixed_cloud_usd') AS FLOAT64) AS fixed_cloud_usd,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.fixed_cloud_usd_7d') AS FLOAT64) AS fixed_cloud_usd_7d,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.trial_credit_usd_day') AS FLOAT64) AS trial_credit_usd_day,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.trial_adjusted_variable_margin_pct') AS FLOAT64) AS trial_adjusted_variable_margin_pct,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.trial_adjusted_variable_margin_pct_7d') AS FLOAT64) AS trial_adjusted_variable_margin_pct_7d,
    -- Monthly software profit (reader-first: null on a margin_daily view that predates the columns).
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.real_prod_cogs_usd') AS FLOAT64) AS real_prod_cogs_usd,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.real_prod_cogs_usd_7d') AS FLOAT64) AS real_prod_cogs_usd_7d,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.monthly_software_profit_usd') AS FLOAT64) AS monthly_software_profit_usd,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.monthly_software_profit_usd_7d') AS FLOAT64) AS monthly_software_profit_usd_7d,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.monthly_software_profit_median_usd_7d') AS FLOAT64) AS monthly_software_profit_median_usd_7d,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.trial_adjusted_gross_margin_pct') AS FLOAT64) AS trial_adjusted_gross_margin_pct,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.trial_adjusted_gross_margin_pct_7d') AS FLOAT64) AS trial_adjusted_gross_margin_pct_7d,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.trial_adjusted_gross_margin_median_pct_7d') AS FLOAT64) AS trial_adjusted_gross_margin_median_pct_7d,
    -- Profit basis 2026-12-18.1 (reader-first: null on a margin_daily view that predates the columns).
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.prepaid_revenue_usd_day') AS FLOAT64) AS prepaid_revenue_usd_day,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.trial_conversion_rate_organic') AS FLOAT64) AS trial_conversion_rate_organic,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.prepaid_basis_monthly_software_profit_usd_7d') AS FLOAT64) AS prepaid_basis_monthly_software_profit_usd_7d,
    SAFE_CAST(JSON_VALUE(TO_JSON_STRING(m), '$.prepaid_basis_gross_margin_pct_7d') AS FLOAT64) AS prepaid_basis_gross_margin_pct_7d,
    JSON_VALUE(TO_JSON_STRING(m), '$.profit_headline_basis_version') AS profit_headline_basis_version
  FROM \`based-hardware.omi_finops.margin_daily\` AS m
  WHERE ${WINDOW}
), matched_plans AS (
  SELECT FORMAT_DATE('%F', p.date) AS day, p.segment, p.component, p.usd, p.run_id
  FROM plan_rows AS p
  JOIN revisions AS r USING (date)
  JOIN margin AS m ON m.day = FORMAT_DATE('%F', p.date)
    AND m.current_basis AND m.complete AND m.basis_version = p.basis_version
  WHERE p.inputs_settled AND p.revision = r.revision
    AND p.component IN ('ledger_variable_total', 'ledger_all_in_total')
)
SELECT TO_JSON_STRING(STRUCT(
  ARRAY(SELECT AS STRUCT day, line, in_all_in, in_margin_basis, basis_class, usd,
          basis_version, source, status, n_rows
        FROM lines ORDER BY day, line) AS lines,
  ARRAY(SELECT AS STRUCT day, basis_version, current_basis, complete,
          variable_usd, all_in_usd, memo_usd, mrr_usd, revenue_day_usd,
          variable_cents, all_in_cents, variable_margin_pct, all_in_margin_pct,
          variable_usd_7d, all_in_usd_7d, revenue_day_usd_7d,
          variable_margin_pct_7d, all_in_margin_pct_7d,
          fixed_cloud_usd, fixed_cloud_usd_7d, trial_credit_usd_day,
          trial_adjusted_variable_margin_pct, trial_adjusted_variable_margin_pct_7d,
          real_prod_cogs_usd, real_prod_cogs_usd_7d,
          monthly_software_profit_usd, monthly_software_profit_usd_7d,
          monthly_software_profit_median_usd_7d,
          trial_adjusted_gross_margin_pct, trial_adjusted_gross_margin_pct_7d,
          trial_adjusted_gross_margin_median_pct_7d,
          prepaid_revenue_usd_day, trial_conversion_rate_organic,
          prepaid_basis_monthly_software_profit_usd_7d, prepaid_basis_gross_margin_pct_7d,
          profit_headline_basis_version
        FROM margin ORDER BY day) AS margin,
  ARRAY(SELECT AS STRUCT day, segment, component, usd, run_id
        FROM matched_plans ORDER BY day, segment, component) AS plans,
  ARRAY(SELECT AS STRUCT FORMAT_DATE('%F', s.date) AS day, segment,
          ARRAY(SELECT AS STRUCT mrr_usd FROM book
                WHERE date = s.date AND plan = s.segment AND plan != 'system') AS revenue
        FROM plan_segments AS s ORDER BY day, segment) AS planSegments
)) AS ledger`;

/** One ledger line on one day, newest run per source, provisional dropped. */
export interface LedgerLine {
  day: string;
  line: string;
  usd: number;
  inAllIn: boolean;
  inMarginBasis: boolean;
  basisClass: string | null;
  /** Comma-joined distinct basis versions of the summed rows. */
  basisVersion: string;
  source: string;
  status: string;
  rows: number;
}

/** One `margin_daily` row. Missing numbers stay null, never 0. */
export interface LedgerMarginDay {
  day: string;
  basisVersion: string | null;
  currentBasis: boolean;
  complete: boolean;
  variableUsd: number | null;
  allInUsd: number | null;
  variableCents?: number | null;
  allInCents?: number | null;
  memoUsd: number | null;
  mrrUsd: number | null;
  revenueDayUsd: number | null;
  variableMarginPct: number | null;
  allInMarginPct: number | null;
  variableUsd7d: number | null;
  allInUsd7d: number | null;
  revenueDayUsd7d: number | null;
  variableMarginPct7d: number | null;
  allInMarginPct7d: number | null;
  fixedCloudUsd?: number | null;
  fixedCloudUsd7d?: number | null;
  trialCreditUsdDay?: number | null;
  trialAdjustedVariableMarginPct?: number | null;
  trialAdjustedVariableMarginPct7d?: number | null;
  /** Real Prod COGS for the day. Null when the view has no such column. */
  realProdCogsUsd?: number | null;
  realProdCogsUsd7d?: number | null;
  /** (trial-adjusted revenue − Real Prod COGS) × 30.44. Null when the view has no such column. */
  monthlySoftwareProfitUsd?: number | null;
  monthlySoftwareProfitUsd7d?: number | null;
  monthlySoftwareProfitMedianUsd7d?: number | null;
  trialAdjustedGrossMarginPct?: number | null;
  trialAdjustedGrossMarginPct7d?: number | null;
  trialAdjustedGrossMarginMedianPct7d?: number | null;
  /** Profit basis 2026-12-18.1 (David Zhang 2026-12-18): prepaid-term revenue $/day. Null before the view has it. */
  prepaidRevenueUsdDay?: number | null;
  trialConversionRateOrganic?: number | null;
  /** 7-day monthly software profit and gross margin on basis 2026-12-18.1, computed by the view. */
  prepaidBasisMonthlySoftwareProfitUsd7d?: number | null;
  prepaidBasisGrossMarginPct7d?: number | null;
  /** The view's headline profit basis: "2026-12-18.1" on a row whose 7-day new-basis figures exist,
   * else null (unavailable). Readers show only 2026-12-18.1 figures, never the old profit basis. */
  profitHeadlineBasisVersion?: string | null;
}

export interface LedgerPlanCost {
  day: string;
  segment: string;
  component: string;
  usd: number;
  runId: string;
}

export interface LedgerPlanSegment {
  day: string;
  segment: string;
  mrrUsd: number;
}

export interface LedgerHistory {
  lines: LedgerLine[];
  margin: LedgerMarginDay[];
  plans?: LedgerPlanCost[];
  planSegments?: LedgerPlanSegment[];
}

type Raw = Record<string, unknown>;

/** NUMERIC/FLOAT64 arrive as numbers or strings; null stays null. */
function num(v: unknown): number | null {
  if (v == null) return null;
  if (typeof v === "string" && v.trim() === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}
const bool = (v: unknown) => v === true || v === "true";
const str = (v: unknown) => (typeof v === "string" ? v : null);

export function parseLedgerLines(rows: Raw[]): LedgerLine[] {
  return rows.flatMap((r) => {
    const day = str(r.day);
    const line = str(r.line);
    const usd = num(r.usd);
    // A row without a value is not a $0 line; leave it out and let the day's
    // margin_daily completeness decide whether the day renders.
    if (!day || !line || usd == null) return [];
    return [
      {
        day,
        line,
        usd,
        inAllIn: bool(r.in_all_in),
        inMarginBasis: bool(r.in_margin_basis),
        basisClass: str(r.basis_class),
        basisVersion: str(r.basis_version) ?? "none",
        source: str(r.source) ?? "",
        status: str(r.status) ?? "",
        rows: num(r.n_rows) ?? 0,
      },
    ];
  });
}

export function parseMarginDaily(rows: Raw[]): LedgerMarginDay[] {
  return rows.flatMap((r) => {
    const day = str(r.day);
    if (!day) return [];
    return [
      {
        day,
        basisVersion: str(r.basis_version),
        currentBasis: bool(r.current_basis),
        complete: bool(r.complete),
        variableUsd: num(r.variable_usd),
        allInUsd: num(r.all_in_usd),
        variableCents: num(r.variable_cents),
        allInCents: num(r.all_in_cents),
        memoUsd: num(r.memo_usd),
        mrrUsd: num(r.mrr_usd),
        revenueDayUsd: num(r.revenue_day_usd),
        variableMarginPct: num(r.variable_margin_pct),
        allInMarginPct: num(r.all_in_margin_pct),
        variableUsd7d: num(r.variable_usd_7d),
        allInUsd7d: num(r.all_in_usd_7d),
        revenueDayUsd7d: num(r.revenue_day_usd_7d),
        variableMarginPct7d: num(r.variable_margin_pct_7d),
        allInMarginPct7d: num(r.all_in_margin_pct_7d),
        fixedCloudUsd: num(r.fixed_cloud_usd),
        fixedCloudUsd7d: num(r.fixed_cloud_usd_7d),
        trialCreditUsdDay: num(r.trial_credit_usd_day),
        trialAdjustedVariableMarginPct: num(
          r.trial_adjusted_variable_margin_pct
        ),
        trialAdjustedVariableMarginPct7d: num(
          r.trial_adjusted_variable_margin_pct_7d
        ),
        realProdCogsUsd: num(r.real_prod_cogs_usd),
        realProdCogsUsd7d: num(r.real_prod_cogs_usd_7d),
        monthlySoftwareProfitUsd: num(r.monthly_software_profit_usd),
        monthlySoftwareProfitUsd7d: num(r.monthly_software_profit_usd_7d),
        monthlySoftwareProfitMedianUsd7d: num(
          r.monthly_software_profit_median_usd_7d
        ),
        trialAdjustedGrossMarginPct: num(r.trial_adjusted_gross_margin_pct),
        trialAdjustedGrossMarginPct7d: num(
          r.trial_adjusted_gross_margin_pct_7d
        ),
        trialAdjustedGrossMarginMedianPct7d: num(
          r.trial_adjusted_gross_margin_median_pct_7d
        ),
        prepaidRevenueUsdDay: num(r.prepaid_revenue_usd_day),
        trialConversionRateOrganic: num(r.trial_conversion_rate_organic),
        prepaidBasisMonthlySoftwareProfitUsd7d: num(
          r.prepaid_basis_monthly_software_profit_usd_7d
        ),
        prepaidBasisGrossMarginPct7d: num(r.prepaid_basis_gross_margin_pct_7d),
        profitHeadlineBasisVersion: str(r.profit_headline_basis_version),
      },
    ];
  });
}

/** Parse the one-statement result (`LEDGER_QUERY`'s single JSON cell). */
export function parseLedger(json: string): LedgerHistory {
  const parsed = JSON.parse(json || "{}") as {
    lines?: Raw[];
    margin?: Raw[];
    plans?: Raw[];
    planSegments?: (Raw & { revenue?: Raw[] })[];
  };
  return {
    lines: parseLedgerLines(parsed.lines ?? []),
    margin: parseMarginDaily(parsed.margin ?? []),
    plans: (parsed.plans ?? []).flatMap((r) => {
      const day = str(r.day);
      const segment = str(r.segment);
      const component = str(r.component);
      const runId = str(r.run_id);
      const usd = num(r.usd);
      return day && segment && component && runId && usd != null
        ? [{ day, segment, component, runId, usd }]
        : [];
    }),
    planSegments: (parsed.planSegments ?? []).flatMap((r) => {
      const day = str(r.day);
      const segment = str(r.segment);
      const revenue = r.revenue ?? [];
      // Duplicate book rows invalidate the whole day's plan result.
      const mrrUsd = revenue.length === 1 ? num(revenue[0].mrr_usd) : 0;
      return day && segment && mrrUsd != null && revenue.length <= 1
        ? [{ day, segment, mrrUsd }]
        : [];
    }),
  };
}

/** Settled ledger days before `today` (UTC, YYYY-MM-DD), `days` back, in one
 * BigQuery statement. */
export async function fetchLedgerHistory(
  today: string,
  days = LEDGER_READ_DAYS
): Promise<LedgerHistory> {
  const bq = getGcpBillingClient();
  if (!bq) throw new WallSourceError("FinOps BigQuery client unavailable");
  let rows: { ledger?: string }[];
  try {
    [rows] = await bq.query({
      query: LEDGER_QUERY,
      params: { today: new BigQueryDate(today), days },
      // spend_daily is date-partitioned and tiny (~0.5 MB in total);
      // margin_daily is a view over it and plan_revenue_daily.
      maximumBytesBilled: String(200 * 1024 * 1024),
      jobTimeoutMs: 30_000,
    });
  } catch (error) {
    throw bigQueryFailure(
      error,
      [
        "omi_finops.spend_daily",
        "omi_finops.margin_daily",
        "omi_finops.unit_cost_daily",
      ],
      "Margin ledger read failed",
      true
    );
  }
  // Zero margin_daily rows is a successful read of an empty ledger, not an
  // outage: it is returned as is (and so replaces a cached good value), and
  // `usableLedger` turns it into "Ledger unavailable" everywhere, with or
  // without spend rows (review r2). Only a failed query keeps the last good
  // value under the leg backoff.
  return parseLedger(rows[0]?.ledger ?? "{}");
}
