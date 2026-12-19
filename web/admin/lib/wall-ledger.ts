/**
 * Omi TV cost and margin frames from the one margin ledger (SCA-5490): the
 * `cost` frame (Cost vs revenue) and the `variableMargin` series (the Software
 * profit tile; the series keeps its name) read `omi_finops.spend_daily` and
 * `omi_finops.margin_daily` only (`lib/services/finops-ledger.ts`). No
 * billing-export sum, vendor API, dated constant or one-time-spike rule is
 * applied here: the ledger owns the method (line membership basis 2026-11-28.1,
 * David's rulings 2026-11-28; headline profit basis 2026-12-18.1 from 2026-12-19).
 *
 * Kill switch `OMI_TV_COST_SOURCE`: `ledger` (default) or `legacy`, which keeps
 * the previous all-in model (`lib/wall-cost.ts`) byte for byte.
 *
 * A day whose rows are not all on the current basis, or that margin_daily does
 * not call complete, renders as a gap (null fields), never with old-method
 * numbers and never as $0.
 */
import {
  LEDGER_BASIS,
  LedgerHistory,
  LedgerLine,
  LedgerMarginDay,
} from "./services/finops-ledger";
import { isoDay, shiftDay } from "./qualified-activity";

export { LEDGER_BASIS };
/** Month factor of the ledger contract (margin_daily's revenue_day_usd). */
export const LEDGER_DAYS_PER_MONTH = 30.44;

/** Per-day tolerance between the summed line rows and margin_daily's totals. */
export const LEDGER_RECONCILE_USD = 0.01;
/** The ledger leg is re-read this often all day, not once per UTC day: the
 * finops job loads D−2 around 15:30Z and may publish a corrected run later
 * the same day (review r2). One date-bounded statement, well under 1 MB
 * scanned, capped at 200 MiB billed: about 32 reads a day. */
export const LEDGER_REFRESH_MS = 45 * 60_000;

export type TvCostSource = "ledger" | "legacy";
/** `legacy` only when set to exactly that (case and spaces ignored). */
export function tvCostSource(
  env: Record<string, string | undefined> = process.env
): TvCostSource {
  return env.OMI_TV_COST_SOURCE?.trim().toLowerCase() === "legacy"
    ? "legacy"
    : "ledger";
}

/** Stacked TV groups, variable first (the board's stack order). */
export const VARIABLE_GROUPS = [
  "gcpUsage",
  "llm",
  "stt",
  "feesPinecone",
  "otherVariable",
] as const;
export const FIXED_GROUPS = [
  "gcpFixed",
  "saasInfra",
  "prodSaas",
  "otherFixed",
] as const;
/** Product SaaS and PostHog. Real Prod COGS includes them even when Option A leaves them memo. */
export const PROD_SAAS_LINES = [
  "saas_product_runtime",
  "saas_posthog",
] as const;
export function isProdSaasLine(line: string): boolean {
  return line === "saas_product_runtime" || line === "saas_posthog";
}
export type LedgerGroup =
  | (typeof VARIABLE_GROUPS)[number]
  | (typeof FIXED_GROUPS)[number];
const VARIABLE = new Set<string>(VARIABLE_GROUPS);

/** Named non-GCP-service lines → their TV group (contract table). `gcp:*`
 * service lines go by class: variable = GCP usage, fixed = GCP fixed. The
 * `saasInfra` group (legend "Non-GCP infra") holds infra_non_gcp only: under
 * Option A (2026-12-06) every `saas_*` line is memo, and a `saas_*` line still
 * flagged into all-in is not infra, so it falls back to Other fixed by its
 * flags (counted, never dropped). */
const LINE_GROUP: Record<string, LedgerGroup> = {
  gcp_vertex_ai: "llm",
  gcp_gemini_api: "llm",
  llm_openai: "llm",
  llm_anthropic_api: "llm",
  openrouter_run_rate: "llm",
  stt_soniox: "stt",
  stt_deepgram: "stt",
  stt_modulate_run_rate: "stt",
  stripe_fees_subscription: "feesPinecone",
  pinecone: "feesPinecone",
  infra_non_gcp: "saasInfra",
};

/** Per-vendor tooltip fields (never stacked). Memo lines are in no total. */
export const LEDGER_DETAIL: Record<string, string> = {
  llm_openai: "openai",
  llm_anthropic_api: "anthropic",
  gcp_vertex_ai: "vertexPaygo",
  gcp_gemini_api: "vertexPaygo",
  stt_soniox: "soniox",
  stt_modulate_run_rate: "modulate",
  stripe_fees_subscription: "stripeSubscription",
  pinecone: "pinecone",
  saas_engineering_tooling: "engineeringTooling",
  replicate: "replicateMemo",
  xai: "xaiMemo",
  saas_anthropic_seats: "anthropicSeatsMemo",
  saas_coding_plans: "codingPlansMemo",
  gcp_vertex_provisioned_throughput: "ptMemo",
  gcp_dev: "devMemo",
  // One-off GCP charges, memo: null on every day the ledger writes no such line.
  gcp_one_time: "gcpOneTimeMemo",
  // basis_class `crosscheck`: a model beside a measured line, never a cost.
  stt_modulate_modelled: "modulateModelled",
};
const DETAIL_FIELDS = Array.from(new Set(Object.values(LEDGER_DETAIL)));

export type LineClass = "variable" | "fixed" | "memo" | "crosscheck";
/** The flags decide, not the line name: in_margin_basis = variable cost,
 * in_all_in only = fixed, neither = memo. A `crosscheck` row (e.g. the
 * Modulate volume model) is never a cost, whatever its flags. */
export function lineClass(
  l: Pick<LedgerLine, "inAllIn" | "inMarginBasis"> &
    Partial<Pick<LedgerLine, "basisClass">>
): LineClass {
  if (l.basisClass === "crosscheck") return "crosscheck";
  return l.inMarginBasis ? "variable" : l.inAllIn ? "fixed" : "memo";
}

/** The TV group of a line, or null for a memo or crosscheck line. A known line whose flags
 * no longer match its group, and any unknown line, fall back by its flags to
 * Other variable / Other fixed: never dropped. */
export function ledgerGroup(
  l: Pick<LedgerLine, "line" | "inAllIn" | "inMarginBasis"> &
    Partial<Pick<LedgerLine, "basisClass">>
): LedgerGroup | null {
  const cls = lineClass(l);
  if (cls === "memo" || cls === "crosscheck") return null;
  if (l.line.startsWith("gcp:"))
    return cls === "variable" ? "gcpUsage" : "gcpFixed";
  // Product SaaS and PostHog flagged into all-in stack in their own group, so the
  // all-in reconcile still counts them once. Memo copies stay out of that
  // sum (null here); the cost frame draws them on top of all-in.
  if (isProdSaasLine(l.line) && cls === "fixed") return "prodSaas";
  // Option A makes every other saas_* line memo (null above); one still flagged
  // all-in has no table entry and falls back to Other fixed/variable.
  const known = LINE_GROUP[l.line];
  if (known && VARIABLE.has(known) === (cls === "variable")) return known;
  return cls === "variable" ? "otherVariable" : "otherFixed";
}

export type Row = Record<string, number | string | null>;

const round = (v: number | null | undefined, digits = 2) =>
  v == null || !Number.isFinite(v)
    ? null
    : Math.round(v * 10 ** digits) / 10 ** digits;
const ts = (day: string) => `${day}T00:00:00Z`;

export interface LedgerDayState {
  day: string;
  margin: LedgerMarginDay | null;
  lines: LedgerLine[];
  /** Null when the day renders; else why it is a gap. */
  gap: string | null;
}

/** Why a ledger day is not usable, or null when it is. ONE rule for every
 * ledger consumer (the cost chart, All-in/day, Cost / user, Margin by plan and
 * the Variable margin tile): current basis, complete, spend rows that
 * reconcile with margin_daily within $0.01, and a 7-day
 * margin exists. */
export function ledgerDayGap(
  margin: LedgerMarginDay | null,
  lines: LedgerLine[]
): string | null {
  if (!margin && !lines.length) return "no ledger rows";
  if (!margin) return "no margin_daily row";
  if (!lines.length) return "no spend_daily rows";
  const versions = new Set(
    [
      ...(margin.basisVersion ?? "none").split(","),
      ...lines.flatMap((l) => l.basisVersion.split(",")),
    ].map((v) => v.trim())
  );
  versions.delete(LEDGER_BASIS);
  // margin_daily marks a current-version day not current only while it still
  // holds pre-Option-A saas_* cost rows (not restated since 2026-12-06).
  if (!margin.currentBasis && !versions.size)
    return "old method (pre-Option A SaaS rows, not yet restated)";
  if (!margin.currentBasis || versions.size)
    return `old method (basis ${
      Array.from(versions).sort().join(", ") || margin.basisVersion || "none"
    })`;
  if (!margin.complete)
    return "incomplete (billing_export, llm_openai, mercury or stripe_fees_subscription missing)";
  // in_margin_basis implies in_all_in from this basis on; a row breaking that
  // would stack variable cost outside the all-in total.
  if (
    lines.some(
      (l) => lineClass(l) !== "crosscheck" && l.inMarginBasis && !l.inAllIn
    )
  )
    return "contract violation (variable line outside all-in)";
  if (margin.allInUsd == null || margin.variableUsd == null)
    return "no cost total";
  // The stack must be the totals it claims: sum the unrounded line dollars
  // (rounding is display-only) and compare with margin_daily, read in the same
  // statement. A mismatch is a gap with its reason, never a drawn stack.
  let allIn = 0;
  let variable = 0;
  for (const l of lines) {
    const group = ledgerGroup(l);
    if (!group) continue;
    allIn += l.usd;
    if (VARIABLE.has(group)) variable += l.usd;
  }
  const usd = (v: number) => "$" + v.toFixed(2);
  if (Math.abs(allIn - margin.allInUsd) > LEDGER_RECONCILE_USD)
    return `stack ≠ margin_daily all-in (${usd(allIn)} vs ${usd(
      margin.allInUsd
    )})`;
  if (Math.abs(variable - margin.variableUsd) > LEDGER_RECONCILE_USD)
    return `stack ≠ margin_daily variable (${usd(variable)} vs ${usd(
      margin.variableUsd
    )})`;
  if (margin.variableMarginPct7d == null)
    return "no 7-day margin (a day in its window is missing or incomplete)";
  return null;
}

/** The ledger as read, or undefined when it cannot stand behind a number:
 * not read, or margin_daily returned no rows (spend rows alone are not a
 * ledger, review r2). Every consumer goes through this. */
export function usableLedger(
  ledger: LedgerHistory | undefined
): LedgerHistory | undefined {
  return ledger && ledger.margin.length > 0 ? ledger : undefined;
}

function linesByDay(ledger: LedgerHistory | undefined) {
  const lines = new Map<string, LedgerLine[]>();
  for (const l of ledger?.lines ?? [])
    lines.set(l.day, [...(lines.get(l.day) ?? []), l]);
  return lines;
}

/** Newest ledger day that renders (no gap), or null. Displayed freshness is
 * this date, never the day the ledger was read. */
export function ledgerThrough(ledger: LedgerHistory | undefined) {
  return Array.from(ledgerAllInByDay(ledger).keys()).sort().at(-1) ?? null;
}

/** Every calendar day from `days − 1` before the newest ledger day to it, each
 * with its rows and gap reason. A day with no row at all is a gap. */
export function ledgerDays(
  ledger: LedgerHistory | undefined,
  days: number
): LedgerDayState[] {
  ledger = usableLedger(ledger);
  if (!ledger) return [];
  const all = [
    ...ledger.margin.map((m) => m.day),
    ...ledger.lines.map((l) => l.day),
  ].sort();
  const last = all.at(-1);
  if (!last) return [];
  const margin = new Map(ledger.margin.map((m) => [m.day, m]));
  const lines = linesByDay(ledger);
  const end = new Date(ts(last));
  return Array.from({ length: days }, (_, i) => {
    const day = isoDay(shiftDay(end, i - days + 1));
    const m = margin.get(day) ?? null;
    const l = lines.get(day) ?? [];
    return { day, margin: m, lines: l, gap: ledgerDayGap(m, l) };
  });
}

/** Ledger all-in USD per renderable day (gap days absent, never 0). */
export function ledgerAllInByDay(ledger: LedgerHistory | undefined) {
  ledger = usableLedger(ledger);
  const lines = linesByDay(ledger);
  const out = new Map<string, number>();
  for (const m of ledger?.margin ?? [])
    if (ledgerDayGap(m, lines.get(m.day) ?? []) == null)
      out.set(m.day, m.allInUsd!);
  return out;
}

/** Option A Prod Fixed Cloud USD/day per renderable day (gap days absent, never 0).
 * Reads `margin_daily.fixed_cloud_usd`. When the explicit column is absent on an
 * older view, sums only permitted fixed cloud lines (`gcp:*` and `infra_non_gcp`),
 * and omits the day (unavailable, never $0) when none are present. */
export function ledgerFixedCloudByDay(ledger: LedgerHistory | undefined) {
  ledger = usableLedger(ledger);
  const lines = linesByDay(ledger);
  const out = new Map<string, number>();
  for (const m of ledger?.margin ?? []) {
    const dayLines = lines.get(m.day) ?? [];
    if (ledgerDayGap(m, dayLines) != null) continue;
    if (m.fixedCloudUsd != null) {
      out.set(m.day, m.fixedCloudUsd);
      continue;
    }
    const permitted = dayLines.filter(
      (l) =>
        lineClass(l) === "fixed" &&
        (l.line.startsWith("gcp:") || l.line === "infra_non_gcp")
    );
    if (permitted.length === 0) continue;
    out.set(
      m.day,
      permitted.reduce((sum, l) => sum + l.usd, 0)
    );
  }
  return out;
}

/** Real Prod COGS: every in-all-in line, plus Product SaaS and PostHog even when memo.
 * A line that is both is counted once. Cross-checks never count. */
export function realProdCogsUsd(lines: LedgerLine[]): number {
  let sum = 0;
  for (const l of lines) {
    if (l.basisClass === "crosscheck") continue;
    if (l.inAllIn || isProdSaasLine(l.line)) sum += l.usd;
  }
  return sum;
}

/** Product SaaS and PostHog dollars that are not already inside all-in. */
export function memoProdSaasUsd(lines: LedgerLine[]): number {
  let sum = 0;
  for (const l of lines) {
    if (l.basisClass === "crosscheck") continue;
    if (isProdSaasLine(l.line) && !l.inAllIn) sum += l.usd;
  }
  return sum;
}

export interface SoftwareProfitNumbers {
  realProdCogsUsd: number | null;
  realProdCogsUsd7d: number | null;
  monthlySoftwareProfitUsd: number | null;
  monthlySoftwareProfitUsd7d: number | null;
  monthlySoftwareProfitMedianUsd7d: number | null;
  trialAdjustedGrossMarginPct: number | null;
  trialAdjustedGrossMarginPct7d: number | null;
  trialAdjustedGrossMarginMedianPct7d: number | null;
}

const prefer = (view: number | null | undefined, computed: number | null) =>
  view != null && Number.isFinite(view) ? view : computed;

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/** A settled day for software-profit math. The 7-day variable-margin field may
 * still be null (the view has not published it); every other usable-day check
 * still applies, so a broken stack never becomes a profit. */
function profitDaySettled(
  margin: LedgerMarginDay,
  lines: LedgerLine[]
): boolean {
  const gap = ledgerDayGap(margin, lines);
  return gap == null || gap.startsWith("no 7-day margin");
}

type ProfitDaily = {
  cogs: number;
  trialRevenue: number;
  profitMonth: number;
  marginPct: number;
};

function profitDaily(
  margin: LedgerMarginDay,
  lines: LedgerLine[]
): ProfitDaily | null {
  if (!lines.length || !profitDaySettled(margin, lines)) return null;
  const revenue = margin.revenueDayUsd;
  const trial = margin.trialCreditUsdDay;
  if (revenue == null || revenue <= 0 || trial == null) return null;
  const trialRevenue = revenue + trial;
  if (!(trialRevenue > 0)) return null;
  const cogs = realProdCogsUsd(lines);
  return {
    cogs,
    trialRevenue,
    profitMonth: (trialRevenue - cogs) * LEDGER_DAYS_PER_MONTH,
    marginPct: 100 * (1 - cogs / trialRevenue),
  };
}

/**
 * Monthly software profit and trial-adjusted gross margin per ledger day.
 * A view column that is already a number wins. A null column (the view has
 * not been altered yet) is computed from the lines already on the ledger:
 * Real Prod COGS = in_all_in lines plus Product SaaS and PostHog; trial-adjusted
 * revenue = revenue_day_usd + trial_credit_usd_day. The 7-day fields need all
 * seven calendar days ending that day to be settled and to carry a trial credit.
 */
export function softwareProfitMetrics(
  ledger: LedgerHistory | undefined
): Map<string, SoftwareProfitNumbers> {
  const out = new Map<string, SoftwareProfitNumbers>();
  ledger = usableLedger(ledger);
  if (!ledger) return out;
  const lines = linesByDay(ledger);
  const daily = new Map<string, ProfitDaily | null>();
  for (const m of ledger.margin) {
    daily.set(m.day, profitDaily(m, lines.get(m.day) ?? []));
  }
  for (const m of ledger.margin) {
    const day = daily.get(m.day) ?? null;
    const window = Array.from({ length: 7 }, (_, i) =>
      isoDay(shiftDay(new Date(ts(m.day)), i - 6))
    ).map((d) => daily.get(d) ?? null);
    const complete =
      window.length === 7 && window.every((d): d is ProfitDaily => d != null);
    const cogsSum = complete ? window.reduce((s, d) => s + d.cogs, 0) : null;
    const revSum = complete
      ? window.reduce((s, d) => s + d.trialRevenue, 0)
      : null;
    out.set(m.day, {
      realProdCogsUsd: prefer(m.realProdCogsUsd, day ? day.cogs : null),
      realProdCogsUsd7d: prefer(
        m.realProdCogsUsd7d,
        cogsSum != null ? cogsSum / 7 : null
      ),
      monthlySoftwareProfitUsd: prefer(
        m.monthlySoftwareProfitUsd,
        day ? day.profitMonth : null
      ),
      monthlySoftwareProfitUsd7d: prefer(
        m.monthlySoftwareProfitUsd7d,
        cogsSum != null && revSum != null
          ? ((revSum - cogsSum) / 7) * LEDGER_DAYS_PER_MONTH
          : null
      ),
      monthlySoftwareProfitMedianUsd7d: prefer(
        m.monthlySoftwareProfitMedianUsd7d,
        complete ? median(window.map((d) => d.profitMonth)) : null
      ),
      trialAdjustedGrossMarginPct: prefer(
        m.trialAdjustedGrossMarginPct,
        day ? day.marginPct : null
      ),
      trialAdjustedGrossMarginPct7d: prefer(
        m.trialAdjustedGrossMarginPct7d,
        cogsSum != null && revSum != null && revSum > 0
          ? 100 * (1 - cogsSum / revSum)
          : null
      ),
      trialAdjustedGrossMarginMedianPct7d: prefer(
        m.trialAdjustedGrossMarginMedianPct7d,
        complete ? median(window.map((d) => d.marginPct)) : null
      ),
    });
  }
  return out;
}

/** 7-day settled monthly software profit ($/mo) per renderable ledger day.
 * Days without a 7-day figure are absent, never $0. */
export function ledgerSoftwareProfitByDay(ledger: LedgerHistory | undefined) {
  ledger = usableLedger(ledger);
  const lines = linesByDay(ledger);
  const metrics = softwareProfitMetrics(ledger);
  const out = new Map<string, number>();
  for (const m of ledger?.margin ?? []) {
    if (ledgerDayGap(m, lines.get(m.day) ?? []) != null) continue;
    // The headline basis the view names (2026-12-18.1 from 2026-12-19), as on the Software profit tile.
    const value = profitBases(m, metrics.get(m.day)).headline.profit;
    if (value == null) continue;
    out.set(m.day, value);
  }
  return out;
}

/** The `cost` frame: one row per ledger day, last `days` days. Stacked fields
 * per group, `variableTotal` (a line), `allInTotal` = `total`, `memoTotal`
 * (tooltip only; margin_daily.memo_usd, basis_class = 'memo' rows only),
 * `revenuePerDay`, and per-vendor detail (crosscheck lines here only). A gap day keeps its
 * date (and revenue, which no cost basis changes) with every cost field null. A
 * group with no spend lines stays null on a complete day too — never a
 * fabricated $0; `gap: null` is what tells a consumer the groups are final, and
 * the recorded Grafana fixture consumes exactly that shape. */
export function ledgerCostFrame(
  ledger: LedgerHistory | undefined,
  days: number
): Row[] {
  return ledgerDays(ledger, days).map(({ day, margin, lines, gap }) => {
    const row: Row = {
      date: ts(day),
      live: 0,
      costSource: "ledger",
      basisVersion: margin?.basisVersion ?? null,
      gap,
    };
    for (const g of [...VARIABLE_GROUPS, ...FIXED_GROUPS]) row[g] = null;
    for (const f of DETAIL_FIELDS) row[f] = null;
    row.variableTotal = null;
    row.allInTotal = null;
    row.total = null;
    row.memoTotal = null;
    row.realProdCogs = null;
    row.revenuePerDay = round(margin?.revenueDayUsd);
    row.trialAdjustedRevenuePerDay =
      margin?.revenueDayUsd != null && margin.trialCreditUsdDay != null
        ? round(margin.revenueDayUsd + margin.trialCreditUsdDay)
        : null;
    if (gap) return row;
    const add = (field: string, usd: number) =>
      (row[field] = ((row[field] as number | null) ?? 0) + usd);
    for (const l of lines) {
      const group = ledgerGroup(l);
      if (group) add(group, l.usd);
      else if (isProdSaasLine(l.line) && lineClass(l) !== "crosscheck")
        add("prodSaas", l.usd);
      const detail = LEDGER_DETAIL[l.line];
      if (detail) add(detail, l.usd);
    }
    for (const k of Object.keys(row))
      if (typeof row[k] === "number" && k !== "live")
        row[k] = round(row[k] as number);
    row.variableTotal = round(margin!.variableUsd);
    row.allInTotal = round(margin!.allInUsd);
    row.total = row.allInTotal;
    row.memoTotal = round(margin!.memoUsd);
    row.realProdCogs = round(realProdCogsUsd(lines));
    return row;
  });
}

export interface LedgerMargin {
  rows: Row[];
  /** The visible source line under the tile. */
  source: string;
  /** Longer status (API only). */
  status: string;
  /** The usable day the tile headlines (null: unavailable). */
  headlineDay: string | null;
}

const shortDay = (day: string) =>
  new Date(ts(day)).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });

/**
 * The Software profit tile (Margin 50, David Zhang 2026-12-19): the headline is
 * ALWAYS the latest usable day's 7-day monthly software profit and trial-adjusted
 * gross margin on the basis the view names (`profit_headline_basis_version`:
 * 2026-12-18.1 from 2026-12-19, target ≥ 50%), with the old basis 2026-11-28.1
 * beside it as a labelled side figure. `variable_margin_pct_7d` (cash MRR) and
 * `trial_adjusted_variable_margin_pct_7d` ride in the API as diagnostics. A day is
 * usable by `ledgerDayGap`, the rule the cost chart uses. The hourly
 * meter never supplies it and never adds a point. The series ends at that
 * day; its source line names the date, and a newer day that is not usable is
 * named as a gap. No usable day, or no readable ledger, is no headline.
 */
export const PROFIT_BASIS = "2026-12-18.1";

interface BasisFigures {
  version: string;
  profit: number | null | undefined;
  margin: number | null | undefined;
}

/** The two profit bases for one margin_daily row: the headline the view names and the other one. */
export function profitBases(
  m: LedgerMarginDay,
  sw: SoftwareProfitNumbers | undefined
): { headline: BasisFigures; side: BasisFigures } {
  const previous: BasisFigures = {
    version: LEDGER_BASIS,
    profit: sw?.monthlySoftwareProfitUsd7d,
    margin: sw?.trialAdjustedGrossMarginPct7d,
  };
  const prepaid: BasisFigures = {
    version: PROFIT_BASIS,
    profit: m.prepaidBasisMonthlySoftwareProfitUsd7d,
    margin: m.prepaidBasisGrossMarginPct7d,
  };
  // The new basis heads only when the view names it and its 7-day figures are present.
  const switched =
    m.profitHeadlineBasisVersion === PROFIT_BASIS &&
    prepaid.profit != null &&
    prepaid.margin != null;
  return switched
    ? { headline: prepaid, side: previous }
    : { headline: previous, side: prepaid };
}

/** Status clause: the headline basis's 7-day profit and margin first, then the other basis, labelled. */
function headlineBasisText(bases: {
  headline: BasisFigures;
  side: BasisFigures;
}): string {
  const usd = (v: number | null | undefined) =>
    v == null ? "—" : `$${Math.round(v)}/mo`;
  const pct = (v: number | null | undefined) =>
    v == null ? "—" : `${v.toFixed(1)}%`;
  const { headline, side } = bases;
  const sideLabel =
    side.version === LEDGER_BASIS
      ? `old basis ${side.version}`
      : `profit basis ${side.version} (prepaid terms, organic conversion)`;
  return (
    `software profit ${usd(headline.profit)}, gross margin ${pct(
      headline.margin
    )} ` +
    `(headline profit basis ${headline.version}); ${sideLabel} ${usd(
      side.profit
    )}, ` +
    `gross margin ${pct(side.margin)}`
  );
}

function shortUsd(v: number): string {
  const sign = v < 0 ? "-" : "";
  const a = Math.abs(v);
  return a >= 1000
    ? `${sign}$${(a / 1000).toFixed(1)}K`
    : `${sign}$${Math.round(a)}`;
}

export function ledgerVariableMargin(
  ledger: LedgerHistory | undefined,
  opts: { days: number; targetPct: number }
): LedgerMargin {
  ledger = usableLedger(ledger);
  const lines = linesByDay(ledger);
  const profit = softwareProfitMetrics(ledger);
  const margin = [...(ledger?.margin ?? [])]
    .sort((a, b) => a.day.localeCompare(b.day))
    .map((m) => ({ m, gap: ledgerDayGap(m, lines.get(m.day) ?? []) }));
  const headline = margin.filter((d) => d.gap == null).at(-1)?.m ?? null;
  const newest = margin.at(-1) ?? null;
  const rows: Row[] = headline
    ? margin
        .filter(({ m }) => m.day <= headline.day)
        .slice(-opts.days)
        .map(({ m, gap }) => {
          const ok = gap == null;
          const mrr = m.mrrUsd;
          const sw = profit.get(m.day);
          const bases = profitBases(m, sw);
          return {
            date: ts(m.day),
            marginPct: ok ? round(m.variableMarginPct7d, 1) : null,
            trialAdjustedMarginPct: ok
              ? round(m.trialAdjustedVariableMarginPct7d, 1)
              : null,
            profitPerMonth: ok ? round(bases.headline.profit, 0) : null,
            // The 7-day medians exist only on the old basis: a row headlined by 2026-12-18.1
            // carries null rather than old-basis medians beside new-basis headlines.
            profitMedianPerMonth:
              ok && bases.headline.version === LEDGER_BASIS
                ? round(sw?.monthlySoftwareProfitMedianUsd7d, 0)
                : null,
            grossMarginPct: ok ? round(bases.headline.margin, 1) : null,
            grossMarginMedianPct:
              ok && bases.headline.version === LEDGER_BASIS
                ? round(sw?.trialAdjustedGrossMarginMedianPct7d, 1)
                : null,
            // Profit basis 2026-12-18.1 (David Zhang 2026-12-18): the view's own 7-day figures, never
            // re-derived here, null until the view carries them. The tile shows the headline basis
            // the view names (2026-12-18.1 from 2026-12-19); the other basis rides beside it in the
            // API and, labelled "old basis", on the line under the tile.
            profitPerMonthPrepaidBasis: ok
              ? round(m.prepaidBasisMonthlySoftwareProfitUsd7d, 0)
              : null,
            grossMarginPctPrepaidBasis: ok
              ? round(m.prepaidBasisGrossMarginPct7d, 1)
              : null,
            profitPerMonthSide: ok ? round(bases.side.profit, 0) : null,
            grossMarginPctSide: ok ? round(bases.side.margin, 1) : null,
            profitHeadlineBasis: bases.headline.version,
            profitSideBasis: bases.side.version,
            allInMarginPct: ok ? round(m.allInMarginPct7d, 1) : null,
            dayMarginPct: ok ? round(m.variableMarginPct, 1) : null,
            dayTrialAdjustedMarginPct: ok
              ? round(m.trialAdjustedVariableMarginPct, 1)
              : null,
            live: 0,
            costPerMonth:
              ok && m.variableUsd7d != null
                ? round(m.variableUsd7d * LEDGER_DAYS_PER_MONTH, 0)
                : null,
            allInPerMonth:
              ok && m.allInUsd7d != null
                ? round(m.allInUsd7d * LEDGER_DAYS_PER_MONTH, 0)
                : null,
            mrr: round(mrr, 0),
            goalCost:
              mrr != null && mrr > 0
                ? round(mrr * (1 - opts.targetPct / 100), 0)
                : null,
            basisVersion: m.basisVersion,
            gap,
          };
        })
    : [];
  const newerGap =
    headline && newest && newest.m.day > headline.day ? newest : null;
  const sideBasis = headline
    ? profitBases(headline, profit.get(headline.day)).side
    : null;
  const sideText =
    sideBasis && sideBasis.profit != null && sideBasis.margin != null
      ? ` · ${
          sideBasis.version === LEDGER_BASIS
            ? "old basis"
            : `${sideBasis.version.slice(5)} basis`
        } ${shortUsd(sideBasis.profit)}/mo ${sideBasis.margin.toFixed(1)}%`
      : "";
  const source = !ledger
    ? "Ledger unavailable"
    : !headline
    ? "No usable ledger day"
    : `7d settled · ${shortDay(headline.day)}${
        newerGap ? ` · ${shortDay(newerGap.m.day)} gap` : ""
      }${sideText}`;
  const pct = (v: number | null | undefined) =>
    v == null ? "—" : `${v.toFixed(1)}%`;
  const unusable = margin.filter((d) => d.gap != null).length;
  const status = !ledger
    ? "Ledger unavailable: omi_finops.margin_daily not read or returned no rows"
    : [
        `Ledger basis ${LEDGER_BASIS}: omi_finops.spend_daily via margin_daily`,
        `Margin 50: trial-adjusted gross margin, 7-day, headline profit basis ${
          headline
            ? profitBases(headline, profit.get(headline.day)).headline.version
            : PROFIT_BASIS
        }, target ≥ 50%; variable and all-in margins are diagnostics`,
        headline
          ? `headline ${headline.day}: variable ${pct(
              headline.variableMarginPct7d
            )}, trial-adjusted ${pct(
              headline.trialAdjustedVariableMarginPct7d
            )}, all-in ${pct(headline.allInMarginPct7d)}, ${headlineBasisText(
              profitBases(headline, profit.get(headline.day))
            )}${
              headline.profitHeadlineBasisVersion
                ? `, headline basis ${headline.profitHeadlineBasisVersion}`
                : ""
            }`
          : "no usable day",
        newerGap ? `${newerGap.m.day} not usable: ${newerGap.gap}` : null,
        `${unusable} of ${margin.length} ledger days not usable (gaps)`,
      ]
        .filter(Boolean)
        .join(" · ");
  return { rows, source, status, headlineDay: headline?.day ?? null };
}
