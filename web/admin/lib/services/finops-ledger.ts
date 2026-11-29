import { BigQueryDate } from "@google-cloud/bigquery";
import { getGcpBillingClient } from "@/lib/services/gcp-billing";
import { bigQueryFailure, WallSourceError } from "@/lib/wall-source-error";

/**
 * Reader for the one margin ledger (SCA-5490, basis 2026-11-28.1): the TV's
 * cost chart and Variable margin tile read `omi_finops.spend_daily` and the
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

/**
 * ONE statement, so the line rows and margin_daily's totals come from the same
 * table snapshot: two jobs could straddle a producer load and stack one run's
 * lines against another run's totals (review r1 P1). margin_daily is a view
 * over spend_daily; BigQuery reads every table of a statement at one time.
 */
export const LEDGER_QUERY = `
WITH latest AS (
  SELECT date, line, source, status, usd, in_all_in, in_margin_basis, basis_class, basis_version
  FROM \`based-hardware.omi_finops.spend_daily\`
  WHERE ${WINDOW}
    AND status != 'provisional'
  QUALIFY run_id = FIRST_VALUE(run_id) OVER (
    PARTITION BY date, source ORDER BY computed_at DESC, run_id DESC)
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
    variable_margin_pct, all_in_margin_pct,
    variable_usd_7d, all_in_usd_7d, revenue_day_usd_7d,
    variable_margin_pct_7d, all_in_margin_pct_7d
  FROM \`based-hardware.omi_finops.margin_daily\`
  WHERE ${WINDOW}
)
SELECT TO_JSON_STRING(STRUCT(
  ARRAY(SELECT AS STRUCT day, line, in_all_in, in_margin_basis, basis_class, usd,
          basis_version, source, status, n_rows
        FROM lines ORDER BY day, line) AS lines,
  ARRAY(SELECT AS STRUCT day, basis_version, current_basis, complete,
          variable_usd, all_in_usd, memo_usd, mrr_usd, revenue_day_usd,
          variable_margin_pct, all_in_margin_pct,
          variable_usd_7d, all_in_usd_7d, revenue_day_usd_7d,
          variable_margin_pct_7d, all_in_margin_pct_7d
        FROM margin ORDER BY day) AS margin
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
}

export interface LedgerHistory {
  lines: LedgerLine[];
  margin: LedgerMarginDay[];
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
      },
    ];
  });
}

/** Parse the one-statement result (`LEDGER_QUERY`'s single JSON cell). */
export function parseLedger(json: string): LedgerHistory {
  const parsed = JSON.parse(json || "{}") as { lines?: Raw[]; margin?: Raw[] };
  return {
    lines: parseLedgerLines(parsed.lines ?? []),
    margin: parseMarginDaily(parsed.margin ?? []),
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
      ["omi_finops.spend_daily", "omi_finops.margin_daily"],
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
