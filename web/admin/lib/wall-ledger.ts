/**
 * Omi TV cost and margin frames from the one margin ledger (SCA-5490): the
 * `cost` frame (Cost vs revenue) and the `variableMargin` series (Variable
 * margin tile) read `omi_finops.spend_daily` and `omi_finops.margin_daily`
 * only (`lib/services/finops-ledger.ts`). No billing-export sum, vendor API,
 * dated constant or one-time-spike rule is applied here: the ledger owns the
 * method (basis 2026-11-28.1, David's rulings 2026-11-28).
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
/** The hourly margin meter may headline only on this basis. */
export const LEDGER_METER_BASIS = "2026-11-28.1";
/** Month factor of the ledger contract (margin_daily's revenue_day_usd). */
export const LEDGER_DAYS_PER_MONTH = 30.44;

/** Per-day tolerance between the summed line rows and margin_daily's totals. */
export const LEDGER_RECONCILE_USD = 0.01;
/** While the newest settled day (D−2) is not renderable, the ledger leg is
 * re-read this often instead of once per UTC day (the finops job loads D−2
 * around 15:30Z). spend_daily + margin_daily scan well under 1 MB a read. */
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
export const FIXED_GROUPS = ["gcpFixed", "saasInfra", "otherFixed"] as const;
export type LedgerGroup =
  | (typeof VARIABLE_GROUPS)[number]
  | (typeof FIXED_GROUPS)[number];
const VARIABLE = new Set<string>(VARIABLE_GROUPS);

/** Named non-GCP-service lines → their TV group (contract table). `gcp:*`
 * service lines go by class: variable = GCP usage, fixed = GCP fixed; every
 * all-in `saas_*` class line (product runtime, engineering tooling, unknown,
 * PostHog, …) is SaaS & infra. */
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
  gcp_vertex_provisioned_throughput: "ptMemo",
  gcp_dev: "devMemo",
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
  // SaaS & infra is a fixed group: a saas_* line flagged variable follows its
  // flags (Other variable) so variable cost never stacks inside a fixed group.
  const known = l.line.startsWith("saas_") ? "saasInfra" : LINE_GROUP[l.line];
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

/** Why a ledger day cannot render, or null when it can. */
export function ledgerDayGap(
  margin: LedgerMarginDay | null,
  lines: LedgerLine[]
): string | null {
  if (!margin && !lines.length) return "no ledger rows";
  if (!margin) return "no margin_daily row";
  const versions = new Set(
    [
      ...(margin.basisVersion ?? "none").split(","),
      ...lines.flatMap((l) => l.basisVersion.split(",")),
    ].map((v) => v.trim())
  );
  versions.delete(LEDGER_BASIS);
  if (!margin.currentBasis || versions.size)
    return `old method (basis ${
      Array.from(versions).sort().join(", ") || margin.basisVersion || "none"
    })`;
  if (!margin.complete)
    return "incomplete (billing_export, llm_openai or saas_product_runtime missing)";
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
  return null;
}

/** Newest ledger day that renders (no gap), or null. Displayed freshness is
 * this date, never the day the ledger was read. */
export function ledgerThrough(ledger: LedgerHistory | undefined) {
  return Array.from(ledgerAllInByDay(ledger).keys()).sort().at(-1) ?? null;
}

/** The ledger leg's newest settled day is renderable: no early re-read needed.
 * `today` is the UTC day (YYYY-MM-DD); the finops job settles D−2. */
export function ledgerSettled(
  ledger: LedgerHistory | undefined,
  today: string
) {
  const through = ledgerThrough(ledger);
  return (
    through != null && through >= isoDay(shiftDay(new Date(ts(today)), -2))
  );
}

/** Every calendar day from `days − 1` before the newest ledger day to it, each
 * with its rows and gap reason. A day with no row at all is a gap. */
export function ledgerDays(
  ledger: LedgerHistory | undefined,
  days: number
): LedgerDayState[] {
  if (!ledger) return [];
  const all = [
    ...ledger.margin.map((m) => m.day),
    ...ledger.lines.map((l) => l.day),
  ].sort();
  const last = all.at(-1);
  if (!last) return [];
  const margin = new Map(ledger.margin.map((m) => [m.day, m]));
  const lines = new Map<string, LedgerLine[]>();
  for (const l of ledger.lines)
    lines.set(l.day, [...(lines.get(l.day) ?? []), l]);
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
  const lines = new Map<string, LedgerLine[]>();
  for (const l of ledger?.lines ?? [])
    lines.set(l.day, [...(lines.get(l.day) ?? []), l]);
  const out = new Map<string, number>();
  for (const m of ledger?.margin ?? [])
    if (ledgerDayGap(m, lines.get(m.day) ?? []) == null)
      out.set(m.day, m.allInUsd!);
  return out;
}

/** The `cost` frame: one row per ledger day, last `days` days. Stacked fields
 * per group, `variableTotal` (a line), `allInTotal` = `total`, `memoTotal`
 * (tooltip only; margin_daily.memo_usd, basis_class = 'memo' rows only),
 * `revenuePerDay`, and per-vendor detail (crosscheck lines here only). A gap day keeps its
 * date (and revenue, which no cost basis changes) with every cost field null. */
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
    row.revenuePerDay = round(margin?.revenueDayUsd);
    if (gap) return row;
    const add = (field: string, usd: number) =>
      (row[field] = ((row[field] as number | null) ?? 0) + usd);
    for (const l of lines) {
      const group = ledgerGroup(l);
      if (group) add(group, l.usd);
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
    return row;
  });
}

export interface MeterTileLike {
  asOf: string;
  variableMarginPct: number;
  basisVersion: string | null;
}

export interface LedgerMargin {
  rows: Row[];
  /** The visible source line under the tile. */
  source: string;
  /** Longer status (API only). */
  status: string;
  /** The settled day the tile headlines (null: none complete). */
  headlineDay: string | null;
  /** The meter supplies the headline (fresh and on the ledger basis). */
  meterHeadline: boolean;
}

const shortDay = (day: string) =>
  new Date(ts(day)).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
const hour = (iso: string) => iso.slice(0, 16).replace("T", " ") + "Z";

/** A margin_daily day whose reported 7-day margin can be shown. */
const reportable = (m: LedgerMarginDay) =>
  m.currentBasis && m.complete && m.variableMarginPct7d != null;

/**
 * The Variable margin series: margin_daily's reported variable margin on cash
 * MRR (`variable_margin_pct_7d`, ruling h) per settled day, ending at the
 * latest day that has one; that day is the headline. The hourly meter may
 * headline (an extra live row at its hour) only while fresh AND on
 * LEDGER_METER_BASIS; otherwise the source line says `Settled · <date>` and
 * names the stale or mismatched meter.
 */
export function ledgerVariableMargin(
  ledger: LedgerHistory | undefined,
  meter: MeterTileLike | null,
  meterFresh: boolean,
  opts: { days: number; targetPct: number }
): LedgerMargin {
  const margin = [...(ledger?.margin ?? [])].sort((a, b) =>
    a.day.localeCompare(b.day)
  );
  const headline = margin.filter(reportable).at(-1) ?? null;
  const shown = (
    headline ? margin.filter((m) => m.day <= headline.day) : margin
  ).slice(-opts.days);
  const meterOnBasis = meter?.basisVersion === LEDGER_METER_BASIS;
  const meterHeadline = !!meter && meterFresh && meterOnBasis;
  const rows: Row[] = shown.map((m) => {
    const ok = reportable(m);
    const mrr = m.mrrUsd;
    return {
      date: ts(m.day),
      marginPct: ok ? round(m.variableMarginPct7d, 1) : null,
      allInMarginPct:
        m.currentBasis && m.complete ? round(m.allInMarginPct7d, 1) : null,
      dayMarginPct:
        m.currentBasis && m.complete ? round(m.variableMarginPct, 1) : null,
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
    };
  });
  if (meterHeadline)
    rows.push({
      date: meter!.asOf,
      marginPct: round(meter!.variableMarginPct, 1),
      allInMarginPct: null,
      dayMarginPct: null,
      live: 1,
      costPerMonth: null,
      allInPerMonth: null,
      mrr: null,
      goalCost: null,
      basisVersion: meter!.basisVersion,
    });
  const meterNote = !meter
    ? ""
    : !meterOnBasis
    ? ` · meter basis ${meter.basisVersion ?? "none"} ≠ ${LEDGER_METER_BASIS}`
    : !meterFresh
    ? " · meter stale"
    : "";
  const source = meterHeadline
    ? `Hourly meter · ${meter!.asOf.slice(5, 16).replace("T", " ")}Z`
    : headline
    ? `Settled · ${shortDay(headline.day)}${meterNote}`
    : !ledger
    ? `Ledger unavailable${meterNote}`
    : `No complete ledger week${meterNote}`;
  const gaps = margin.filter((m) => !m.currentBasis || !m.complete).length;
  const pct = (v: number | null | undefined) =>
    v == null ? "—" : `${v.toFixed(1)}%`;
  const meterStatus = !meter
    ? "Margin meter row unavailable"
    : !meterOnBasis
    ? `Margin meter basis ${
        meter.basisVersion ?? "none"
      } is not ${LEDGER_METER_BASIS}: no meter headline`
    : meterFresh
    ? `Headline: margin meter hour ${hour(meter.asOf)} (basis ${
        meter.basisVersion
      })`
    : `Margin meter stale since ${hour(meter.asOf)}: no meter headline`;
  const status = [
    `Ledger basis ${LEDGER_BASIS}: omi_finops.spend_daily via margin_daily`,
    "reported variable margin on cash MRR, 7-day",
    headline
      ? `settled through ${headline.day}: variable ${pct(
          headline.variableMarginPct7d
        )}, all-in ${pct(headline.allInMarginPct7d)}`
      : "no complete 7-day window on the current basis",
    `${gaps} of ${margin.length} ledger days old method or incomplete (gaps)`,
    meterStatus,
  ].join(" · ");
  return {
    rows,
    source,
    status,
    headlineDay: headline?.day ?? null,
    meterHeadline,
  };
}
