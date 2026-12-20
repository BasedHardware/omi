import { afterEach, describe, expect, it, vi } from "vitest";
import {
  LEDGER_BASIS,
  LEDGER_QUERY,
  LedgerHistory,
  LedgerLine,
  LedgerMarginDay,
  parseLedger,
  parseLedgerLines,
  parseMarginDaily,
} from "../services/finops-ledger";
import { settledLedgerPlans } from "../wall-ledger-plans";
import {
  FIXED_GROUPS,
  LEDGER_REFRESH_MS,
  VARIABLE_GROUPS,
  ledgerAllInByDay,
  ledgerCostFrame,
  ledgerDayGap,
  ledgerGroup,
  ledgerThrough,
  ledgerSoftwareProfitByDay,
  ledgerVariableMargin,
  softwareProfitMetrics,
  tvCostSource,
  usableLedger,
} from "../wall-ledger";
import {
  dataStatus,
  healthFrames,
  headlineFrames,
  Legs,
  resetSeriesCache,
  seriesPayload,
  SeriesSources,
} from "../wall-series";

const line = (
  day: string,
  name: string,
  usd: number,
  cls: "variable" | "fixed" | "memo",
  basisVersion = LEDGER_BASIS
): LedgerLine => ({
  day,
  line: name,
  usd,
  inAllIn: cls !== "memo",
  inMarginBasis: cls === "variable",
  basisClass: cls,
  basisVersion,
  source: "test",
  status: "measured",
  rows: 1,
});

/** One current-basis day: variable 300, fixed 200, memo 50 (all-in 500). */
function dayLines(day: string, basisVersion = LEDGER_BASIS): LedgerLine[] {
  return [
    line(day, "gcp:firestore:usage", 60, "variable", basisVersion),
    line(day, "gcp:cloud_run:usage", 40, "variable", basisVersion),
    line(day, "gcp:app_engine", 120, "fixed", basisVersion),
    line(day, "gcp_vertex_ai", 30, "variable", basisVersion),
    line(day, "gcp_gemini_api", 5, "variable", basisVersion),
    line(day, "llm_openai", 50, "variable", basisVersion),
    line(day, "llm_anthropic_api", 15, "variable", basisVersion),
    line(day, "stt_soniox", 45, "variable", basisVersion),
    line(day, "stt_modulate_run_rate", 20, "variable", basisVersion),
    line(day, "stripe_fees_subscription", 10, "variable", basisVersion),
    line(day, "pinecone", 25, "variable", basisVersion),
    line(day, "saas_product_runtime", 25, "fixed", basisVersion),
    line(day, "saas_engineering_tooling", 15, "fixed", basisVersion),
    line(day, "saas_posthog", 10, "fixed", basisVersion),
    line(day, "infra_non_gcp", 30, "fixed", basisVersion),
    line(day, "gcp_vertex_provisioned_throughput", 30, "memo", basisVersion),
    line(day, "gcp_dev", 10, "memo", basisVersion),
    line(day, "saas_company_overhead", 6, "memo", basisVersion),
    line(day, "saas_one_time", 4, "memo", basisVersion),
    // A cross-check model, never a cost: in no group and no total.
    {
      ...line(day, "stt_modulate_modelled", 33, "memo", basisVersion),
      basisClass: "crosscheck",
    },
  ];
}

function marginDay(
  day: string,
  over: Partial<LedgerMarginDay> = {}
): LedgerMarginDay {
  return {
    day,
    basisVersion: LEDGER_BASIS,
    currentBasis: true,
    complete: true,
    variableUsd: 300,
    allInUsd: 500,
    memoUsd: 50,
    mrrUsd: 30440,
    revenueDayUsd: 1000,
    variableMarginPct: 70,
    allInMarginPct: 50,
    variableUsd7d: 300,
    allInUsd7d: 500,
    revenueDayUsd7d: 1000,
    variableMarginPct7d: 70,
    allInMarginPct7d: 50,
    ...over,
  };
}

const days = (n: number, last = "2026-11-26") =>
  Array.from({ length: n }, (_, i) =>
    new Date(Date.parse(`${last}T00:00:00Z`) - (n - 1 - i) * 86_400_000)
      .toISOString()
      .slice(0, 10)
  );

function ledger(n = 10, last = "2026-11-26"): LedgerHistory {
  const ds = days(n, last);
  return {
    lines: ds.flatMap((d) => dayLines(d)),
    margin: ds.map((d) => marginDay(d)),
  };
}

afterEach(() => vi.unstubAllEnvs());

describe("kill switch OMI_TV_COST_SOURCE", () => {
  it("defaults to the ledger; only `legacy` selects the old model", () => {
    expect(tvCostSource({})).toBe("ledger");
    expect(tvCostSource({ OMI_TV_COST_SOURCE: "ledger" })).toBe("ledger");
    expect(tvCostSource({ OMI_TV_COST_SOURCE: " Legacy " })).toBe("legacy");
    expect(tvCostSource({ OMI_TV_COST_SOURCE: "legcy" })).toBe("ledger");
  });
});

describe("ledger reads", () => {
  it("reads lines and margin_daily in ONE statement, bounded and parameterized", () => {
    // One statement: one table snapshot for the stack and its totals.
    expect(LEDGER_QUERY.match(/omi_finops\.spend_daily/g)).toHaveLength(1);
    expect(LEDGER_QUERY.match(/omi_finops\.margin_daily/g)).toHaveLength(1);
    expect(LEDGER_QUERY.trim().startsWith("WITH latest AS")).toBe(true);
    expect(LEDGER_QUERY).not.toContain(";");
    expect(
      LEDGER_QUERY.match(/DATE_SUB\(@today, INTERVAL @days DAY\)/g)
    ).toHaveLength(2);
    expect(LEDGER_QUERY).not.toMatch(/SELECT \*/);
    expect(LEDGER_QUERY).toContain("status != 'provisional'");
    expect(LEDGER_QUERY).toContain(
      "QUALIFY run_id = FIRST_VALUE(run_id) OVER (\n    PARTITION BY date, source ORDER BY computed_at DESC, run_id DESC)"
    );
  });

  it("parses the one-statement JSON cell", () => {
    const ledger = parseLedger(
      JSON.stringify({
        lines: [
          {
            day: "2026-11-26",
            line: "llm_openai",
            usd: 0.1 + 0.2,
            in_all_in: true,
            in_margin_basis: true,
            basis_class: "variable",
            basis_version: LEDGER_BASIS,
            source: "openai_admin_api",
            status: "measured",
            n_rows: 2,
          },
        ],
        margin: [{ day: "2026-11-26", current_basis: true, complete: true }],
      })
    );
    // Unrounded: rounding happens only when a frame is displayed.
    expect(ledger.lines[0].usd).toBe(0.1 + 0.2);
    expect(ledger.margin[0]).toMatchObject({
      currentBasis: true,
      mrrUsd: null,
    });
    expect(parseLedger("")).toEqual({
      lines: [],
      margin: [],
      plans: [],
      planSegments: [],
    });
  });

  it("parses rows, keeping missing numbers null (never 0)", () => {
    expect(
      parseLedgerLines([
        {
          day: "2026-11-26",
          line: "llm_openai",
          usd: "12.5",
          in_all_in: true,
          in_margin_basis: true,
          basis_class: "variable",
          basis_version: LEDGER_BASIS,
          source: "openai_admin_api",
          status: "measured",
          n_rows: 1,
        },
        { day: "2026-11-26", line: "pinecone", usd: null },
      ])
    ).toEqual([
      expect.objectContaining({ line: "llm_openai", usd: 12.5, inAllIn: true }),
    ]);
    const [m] = parseMarginDaily([
      {
        day: "2026-11-26",
        current_basis: true,
        complete: false,
        variable_margin_pct_7d: null,
        mrr_usd: "30440",
      },
    ]);
    expect(m.variableMarginPct7d).toBeNull();
    expect(m.mrrUsd).toBe(30440);
    expect(m.complete).toBe(false);
  });
});

describe("ledger → TV groups", () => {
  it("groups the contract lines and falls back by flags for unknown ones", () => {
    const g = (name: string, cls: "variable" | "fixed" | "memo") =>
      ledgerGroup(line("d", name, 1, cls));
    expect(g("gcp:firestore:usage", "variable")).toBe("gcpUsage");
    expect(g("gcp:networking", "fixed")).toBe("gcpFixed");
    expect(g("gcp_vertex_ai", "variable")).toBe("llm");
    expect(g("openrouter_run_rate", "variable")).toBe("llm");
    expect(g("stt_deepgram", "variable")).toBe("stt");
    expect(g("pinecone", "variable")).toBe("feesPinecone");
    // saasInfra (legend "Non-GCP infra") holds infra_non_gcp only.
    expect(g("infra_non_gcp", "fixed")).toBe("saasInfra");
    // Option A: saas_* memo lines are not in the all-in reconcile. Product SaaS and
    // PostHog flagged into all-in stack in their own group; other SaaS falls
    // back to Other fixed.
    for (const saas of ["saas_product_runtime", "saas_posthog"]) {
      expect(g(saas, "memo")).toBeNull();
      expect(g(saas, "fixed")).toBe("prodSaas");
    }
    for (const saas of ["saas_engineering_tooling", "saas_unknown"]) {
      expect(g(saas, "memo")).toBeNull();
      expect(g(saas, "fixed")).toBe("otherFixed");
    }
    expect(g("gcp_one_time", "memo")).toBeNull();
    // An unclassified SaaS class and a retired line still fall back by flags.
    expect(g("saas_new_class", "fixed")).toBe("otherFixed");
    expect(g("saas_company_overhead", "memo")).toBeNull();
    expect(g("saas_one_time", "memo")).toBeNull();
    // A removed line is unknown now: its flags place it.
    expect(g("saas_tooling", "fixed")).toBe("otherFixed");
    expect(g("gcp_dev", "memo")).toBeNull();
    // Unknown lines are never dropped: their flags place them.
    expect(g("new_vendor", "variable")).toBe("otherVariable");
    expect(g("new_tool", "fixed")).toBe("otherFixed");
    expect(g("new_memo", "memo")).toBeNull();
    // basis_class crosscheck is never a cost, even if mis-flagged all-in.
    expect(
      ledgerGroup({
        ...line("d", "stt_modulate_modelled", 1, "variable"),
        basisClass: "crosscheck",
      })
    ).toBeNull();
    // A known line whose flags moved class follows its flags.
    expect(g("pinecone", "fixed")).toBe("otherFixed");
    expect(g("saas_unknown", "variable")).toBe("otherVariable");
    expect(g("infra_non_gcp", "variable")).toBe("otherVariable");
  });

  it("stacks a complete day by group and carries totals, memo and detail", () => {
    const l = ledger(3);
    l.lines.push(line("2026-11-26", "brand_new_api", 7, "variable"));
    l.margin[2] = marginDay("2026-11-26", { variableUsd: 307, allInUsd: 507 });
    const rows = ledgerCostFrame(l, 3);
    expect(rows.map((r) => r.date)).toEqual(
      days(3).map((d) => `${d}T00:00:00Z`)
    );
    const last = rows.at(-1)!;
    // Complete-day empty-group contract: a group with no spend lines is null,
    // never a fabricated 0; `gap: null` is what tells a consumer the day's
    // groups are final. The recorded Grafana run (test_fixtures/
    // cost_panel_grafana_frames.json; verify_cost_panel_local.py's
    // ledgerCostFrame-shaped rows) consumes exactly this shape: a group with
    // no line that day (here Other variable before brand_new_api) is null, and
    // a null group stacks as no height. A gap day carries null for every cost
    // field (see the gap test).
    expect(rows[0].gap).toBeNull();
    expect(rows[0].otherVariable).toBeNull();
    expect(last.otherVariable).toBe(7);
    expect(last.gap).toBeNull();
    expect(last).toMatchObject({
      costSource: "ledger",
      gap: null,
      live: 0,
      gcpUsage: 100,
      llm: 100,
      stt: 65,
      feesPinecone: 35,
      otherVariable: 7,
      gcpFixed: 120,
      // infra_non_gcp only. Product SaaS + PostHog (25 + 10) stack as prod SaaS.
      // Engineering tooling (15) stays Other fixed.
      saasInfra: 30,
      prodSaas: 35,
      otherFixed: 15,
      variableTotal: 307,
      allInTotal: 507,
      total: 507,
      memoTotal: 50,
      revenuePerDay: 1000,
      openai: 50,
      anthropic: 15,
      vertexPaygo: 35,
      soniox: 45,
      modulate: 20,
      stripeSubscription: 10,
      pinecone: 25,
      ptMemo: 30,
      devMemo: 10,
      modulateModelled: 33,
      engineeringTooling: 15,
      // No gcp_one_time line that day: the memo field is present and null.
      gcpOneTimeMemo: null,
    });
    // The stack adds up to the all-in total; memo is in no total.
    const stacked = [
      "gcpUsage",
      "llm",
      "stt",
      "feesPinecone",
      "otherVariable",
      "gcpFixed",
      "saasInfra",
      "prodSaas",
      "otherFixed",
    ].reduce((s, k) => s + ((last[k] as number | null) ?? 0), 0);
    expect(stacked).toBeCloseTo(last.allInTotal as number, 6);
  });

  it("itemizes excluded spend without changing the stack, API cost or profit", () => {
    const day = "2026-12-16";
    const l = ledger(7, day);
    for (const margin of l.margin) margin.trialCreditUsdDay = 50;
    const [before] = ledgerCostFrame(l, 1);
    expect(before).toMatchObject({
      replicateMemo: null,
      xaiMemo: null,
      anthropicSeatsMemo: null,
      codingPlansMemo: null,
    });
    const profit = ledgerSoftwareProfitByDay(l);
    expect(profit.get(day)).toBeCloseTo((1050 - 500) * 30.44);
    l.lines.push(
      line(day, "replicate", 78.19, "memo"),
      line(day, "xai", 0, "memo"),
      line(day, "saas_anthropic_seats", 0, "memo"),
      { ...line(day, "saas_coding_plans", 1.92, "memo"), status: "estimated" }
    );
    l.margin[6].memoUsd = 130.11;
    expect(ledgerCostFrame(l, 1)).toEqual([
      {
        ...before,
        memoTotal: 130.11,
        replicateMemo: 78.19,
        xaiMemo: 0,
        anthropicSeatsMemo: 0,
        codingPlansMemo: 1.92,
      },
    ]);
    expect(ledgerSoftwareProfitByDay(l)).toEqual(profit);
  });

  it("names a current-version day margin_daily holds back for pre-Option A SaaS rows", () => {
    const l = ledger(2);
    const [d0] = days(2);
    l.margin[0] = marginDay(d0, { currentBasis: false });
    const rows = ledgerCostFrame(l, 2);
    expect(rows.map((r) => r.gap)).toEqual([
      "old method (pre-Option A SaaS rows, not yet restated)",
      null,
    ]);
    expect(rows[0].total).toBeNull();
  });

  it("renders an old-basis or incomplete day as a gap, never old numbers or $0", () => {
    const l = ledger(4);
    const [d0, d1, d2] = days(4);
    // d0: rows on the previous basis.
    l.lines = l.lines
      .filter((x) => x.day !== d0)
      .concat(dayLines(d0, "2026-11-06.1"));
    l.margin[0] = marginDay(d0, {
      basisVersion: "2026-11-06.1",
      currentBasis: false,
    });
    // d1: margin_daily says incomplete.
    l.margin[1] = marginDay(d1, { complete: false });
    // d2: no rows at all.
    l.lines = l.lines.filter((x) => x.day !== d2);
    l.margin = l.margin.filter((m) => m.day !== d2);
    const rows = ledgerCostFrame(l, 4);
    expect(rows.map((r) => r.gap)).toEqual([
      "old method (basis 2026-11-06.1)",
      "incomplete (billing_export, llm_openai, mercury or stripe_fees_subscription missing)",
      "no ledger rows",
      null,
    ]);
    // A gap day is unknown cost, so every group and total stays null: the
    // complete-day null (no lines in a group) never leaks as $0 here.
    for (const r of rows.slice(0, 3))
      for (const k of [
        ...VARIABLE_GROUPS,
        ...FIXED_GROUPS,
        "total",
        "variableTotal",
        "allInTotal",
        "memoTotal",
        "openai",
      ])
        expect(r[k]).toBeNull();
    // Revenue is not a cost basis: an old-method cost day keeps its revenue.
    expect(rows[0].revenuePerDay).toBe(1000);
    expect(Array.from(ledgerAllInByDay(l).keys())).toEqual([days(4)[3]]);
  });

  it("gaps a complete day with no spend rows even when the view reports zero cost", () => {
    const [d] = days(1);
    const l: LedgerHistory = {
      lines: [],
      margin: [marginDay(d, { variableUsd: 0, allInUsd: 0 })],
    };
    expect(ledgerCostFrame(l, 1)).toEqual([
      expect.objectContaining({
        gap: "no spend_daily rows",
        total: null,
        revenuePerDay: 1000,
      }),
    ]);
    expect(ledgerAllInByDay(l).size).toBe(0);
    expect(ledgerVariableMargin(l, { days: 1, targetPct: 50 }).source).toBe(
      "No usable ledger day"
    );
  });

  it("gaps a day whose stack does not add up to margin_daily's totals", () => {
    const [d] = days(1);
    // All-in short by 5¢: lines and totals from different runs.
    expect(ledgerDayGap(marginDay(d, { allInUsd: 500.05 }), dayLines(d))).toBe(
      "stack ≠ margin_daily all-in ($500.00 vs $500.05)"
    );
    // All-in agrees but a line moved between variable and fixed.
    expect(
      ledgerDayGap(
        marginDay(d, { variableUsd: 310, allInUsd: 500 }),
        dayLines(d)
      )
    ).toBe("stack ≠ margin_daily variable ($300.00 vs $310.00)");
    // Within a cent is the same day.
    expect(
      ledgerDayGap(marginDay(d, { allInUsd: 500.009 }), dayLines(d))
    ).toBeNull();
    const l: LedgerHistory = {
      lines: dayLines(d),
      margin: [marginDay(d, { allInUsd: 512 })],
    };
    const [row] = ledgerCostFrame(l, 1);
    expect(row.gap).toBe("stack ≠ margin_daily all-in ($500.00 vs $512.00)");
    expect(row.total).toBeNull();
    expect(ledgerAllInByDay(l).size).toBe(0);
  });

  it("sums unrounded line dollars before reconciling", () => {
    const [d] = days(1);
    // Ten 0.4¢ lines: 4¢ in total, 0¢ each if rounded first.
    const lines = [
      ...dayLines(d),
      ...Array.from({ length: 10 }, (_, i) =>
        line(d, `new_api_${i}`, 0.004, "variable")
      ),
    ];
    const m = marginDay(d, { variableUsd: 300.04, allInUsd: 500.04 });
    expect(ledgerDayGap(m, lines)).toBeNull();
    const [row] = ledgerCostFrame({ lines, margin: [m] }, 1);
    expect(row.otherVariable).toBe(0.04);
    expect(row.total).toBe(500.04);
  });

  it("catches a mixed day even when margin_daily calls it current", () => {
    const [d] = days(1);
    const lines = dayLines(d);
    lines[0] = { ...lines[0], basisVersion: "2026-11-06.1" };
    expect(ledgerDayGap(marginDay(d), lines)).toBe(
      "old method (basis 2026-11-06.1)"
    );
  });
});

describe("ledger variable margin", () => {
  const opts = { days: 60, targetPct: 50 };

  it("headlines the latest usable day's reported 7-day margin", () => {
    const l = ledger(9);
    l.margin[7] = marginDay(days(9)[7], {
      variableMarginPct7d: 66.66,
      allInMarginPct7d: 44.44,
    });
    const m = ledgerVariableMargin(l, opts);
    expect(m.headlineDay).toBe("2026-11-26");
    expect(m.rows.at(-1)).toMatchObject({
      date: "2026-11-26T00:00:00Z",
      marginPct: 70,
      allInMarginPct: 50,
      live: 0,
      costPerMonth: 9132,
      mrr: 30440,
      goalCost: 15220,
      gap: null,
    });
    expect(m.rows.at(-2)).toMatchObject({
      marginPct: 66.7,
      allInMarginPct: 44.4,
    });
    expect(m.source).toBe("7d settled · Nov 26");
  });

  it("carries profit basis 2026-12-18.1 beside the headline, as the view computed it", () => {
    const l = ledger(9);
    const last = days(9)[8];
    l.margin[8] = {
      ...l.margin[8],
      prepaidBasisMonthlySoftwareProfitUsd7d: 5964.65,
      prepaidBasisGrossMarginPct7d: 4.712,
      profitHeadlineBasisVersion: "2026-11-28.1",
    };
    const m = ledgerVariableMargin(l, opts);
    expect(m.headlineDay).toBe(last);
    expect(m.rows.at(-1)).toMatchObject({
      profitPerMonthPrepaidBasis: 5965,
      grossMarginPctPrepaidBasis: 4.7,
      profitPerMonthSide: 5965,
      grossMarginPctSide: 4.7,
      profitHeadlineBasis: "2026-11-28.1",
      profitSideBasis: "2026-12-18.1",
    });
    expect(m.source).toBe("7d settled · Nov 26 · 12-18.1 basis $6.0K/mo 4.7%");
    // A view that predates the columns leaves the new basis empty, never $0.
    expect(m.rows.at(-2)).toMatchObject({
      profitPerMonthPrepaidBasis: null,
      grossMarginPctPrepaidBasis: null,
    });
    expect(m.status).toContain("profit basis 2026-12-18.1");
  });

  it("puts basis 2026-12-18.1 on the tile once the view names it the headline", () => {
    const l = ledger(9);
    l.margin[8] = {
      ...l.margin[8],
      monthlySoftwareProfitUsd7d: -10459.03,
      trialAdjustedGrossMarginPct7d: -9.5,
    };
    const before = ledgerVariableMargin(l, opts).rows.at(-1)!;
    l.margin[8] = {
      ...l.margin[8],
      prepaidBasisMonthlySoftwareProfitUsd7d: 5964.65,
      prepaidBasisGrossMarginPct7d: 4.712,
      profitHeadlineBasisVersion: "2026-12-18.1",
    };
    const m = ledgerVariableMargin(l, opts);
    expect(m.rows.at(-1)).toMatchObject({
      profitPerMonth: 5965,
      grossMarginPct: 4.7,
      profitPerMonthSide: before.profitPerMonth,
      grossMarginPctSide: before.grossMarginPct,
      profitHeadlineBasis: "2026-12-18.1",
      profitSideBasis: "2026-11-28.1",
    });
    expect(before.profitPerMonth).toBe(-10459);
    // David Zhang 2026-12-19: the previous basis is labelled "old basis" beside the headline.
    expect(m.source).toBe("7d settled · Nov 26 · old basis -$10.5K/mo -9.5%");
    expect(m.status).toContain(
      "Margin 50: trial-adjusted gross margin, 7-day, headline profit basis 2026-12-18.1, target ≥ 50%"
    );
    // Panel F5: the status clause leads with the headline basis's figures.
    expect(m.status).toContain(
      "software profit $5965/mo, gross margin 4.7% (headline profit basis 2026-12-18.1); old basis 2026-11-28.1 $-10459/mo, gross margin -9.5%"
    );
    // Panel F1: old-basis medians never sit beside new-basis headlines.
    expect(m.rows.at(-1)).toMatchObject({
      profitMedianPerMonth: null,
      grossMarginMedianPct: null,
    });
  });

  it("keeps the previous basis on the tile when the switched view has no 7-day new-basis figures", () => {
    const l = ledger(9);
    l.margin[8] = {
      ...l.margin[8],
      monthlySoftwareProfitUsd7d: -10459.03,
      trialAdjustedGrossMarginPct7d: -9.5,
      prepaidBasisMonthlySoftwareProfitUsd7d: null,
      prepaidBasisGrossMarginPct7d: null,
      profitHeadlineBasisVersion: "2026-12-18.1",
    };
    expect(ledgerVariableMargin(l, opts).rows.at(-1)).toMatchObject({
      profitPerMonth: -10459,
      grossMarginPct: -9.5,
      profitHeadlineBasis: "2026-11-28.1",
    });
  });

  it("falls back to the previous usable day, dated, when the newest has no 7-day value", () => {
    const l = ledger(9);
    l.margin[8] = marginDay(days(9)[8], { variableMarginPct7d: null });
    const m = ledgerVariableMargin(l, opts);
    expect(m.headlineDay).toBe("2026-11-25");
    expect(m.rows.at(-1)?.date).toBe("2026-11-25T00:00:00Z");
    expect(m.source).toBe("7d settled · Nov 25 · Nov 26 gap");
    expect(m.status).toContain("2026-11-26 not usable: no 7-day margin");
    // The chart applies the same rule to the same day.
    expect(ledgerCostFrame(l, 9).at(-1)).toMatchObject({
      total: null,
      gap: "no 7-day margin (a day in its window is missing or incomplete)",
    });
  });

  it("one rule: a view $100 vs stack $101 day gaps the chart and is not the tile's headline", () => {
    const l = ledger(9);
    const d = "2026-11-26";
    l.lines = l.lines.filter((x) => x.day !== d);
    l.lines.push(
      line(d, "llm_openai", 61, "variable"),
      line(d, "gcp:app_engine", 40, "fixed")
    );
    l.margin[8] = marginDay(d, {
      variableUsd: 61,
      allInUsd: 100,
      variableMarginPct7d: 91.2,
    });
    const reason = "stack ≠ margin_daily all-in ($101.00 vs $100.00)";
    const row = ledgerCostFrame(l, 9).at(-1)!;
    expect(row).toMatchObject({
      date: `${d}T00:00:00Z`,
      gap: reason,
      total: null,
    });
    expect(row.variableTotal).toBeNull();
    expect(row.revenuePerDay).toBe(1000);
    expect(ledgerAllInByDay(l).has(d)).toBe(false);
    expect(ledgerThrough(l)).toBe("2026-11-25");

    const m = ledgerVariableMargin(l, opts);
    // margin_daily's own 91.2% for that day is never shown.
    expect(m.headlineDay).toBe("2026-11-25");
    expect(m.rows.some((r) => r.marginPct === 91.2)).toBe(false);
    expect(m.source).toBe("7d settled · Nov 25 · Nov 26 gap");
    expect(m.status).toContain(`2026-11-26 not usable: ${reason}`);

    // Unreconciled every day: no headline at all.
    const all = ledger(3);
    all.margin = all.margin.map((x) => ({ ...x, allInUsd: 100 }));
    const none = ledgerVariableMargin(all, opts);
    expect(none.headlineDay).toBeNull();
    expect(none.rows).toEqual([]);
    expect(none.source).toBe("No usable ledger day");
    expect(ledgerCostFrame(all, 3).every((r) => r.total == null)).toBe(true);
  });

  it("chart and tile agree day by day", () => {
    const l = ledger(8);
    const ds = days(8);
    l.margin[1] = { ...l.margin[1], currentBasis: false };
    l.margin[2] = { ...l.margin[2], complete: false };
    l.margin[3] = { ...l.margin[3], allInUsd: 512 };
    l.margin[4] = { ...l.margin[4], variableMarginPct7d: null };
    l.margin[5] = { ...l.margin[5], variableUsd: 299.5 };
    const chart = new Map(ledgerCostFrame(l, 8).map((r) => [r.date, r]));
    const tile = ledgerVariableMargin(l, opts);
    expect(tile.rows.length).toBe(8);
    for (const r of tile.rows) {
      const c = chart.get(r.date)!;
      expect(r.gap).toBe(c.gap);
      expect(r.marginPct == null).toBe(c.total == null);
    }
    expect(tile.rows.filter((r) => r.gap == null).map((r) => r.date)).toEqual(
      [ds[0], ds[6], ds[7]].map((d) => `${d}T00:00:00Z`)
    );
  });

  it("says Ledger unavailable for zero margin_daily rows, with or without spend rows", () => {
    for (const l of [
      undefined,
      { lines: [], margin: [] },
      { lines: dayLines("2026-11-26"), margin: [] },
    ] as (LedgerHistory | undefined)[]) {
      expect(usableLedger(l)).toBeUndefined();
      const m = ledgerVariableMargin(l, opts);
      expect(m.rows).toEqual([]);
      expect(m.headlineDay).toBeNull();
      expect(m.source).toBe("Ledger unavailable");
      expect(m.status).toBe(
        "Ledger unavailable: omi_finops.margin_daily not read or returned no rows"
      );
      expect(ledgerCostFrame(l, 60)).toEqual([]);
      expect(ledgerAllInByDay(l).size).toBe(0);
      expect(ledgerThrough(l)).toBeNull();
    }
  });

  it("shows no margin (not an older method's) before the backfill lands", () => {
    const l = ledger(9);
    l.margin = l.margin.map((m) =>
      marginDay(m.day, {
        basisVersion: "2026-11-06.1",
        currentBasis: false,
        variableMarginPct7d: 71,
      })
    );
    const m = ledgerVariableMargin(l, opts);
    expect(m.headlineDay).toBeNull();
    expect(m.rows).toEqual([]);
    expect(m.source).toBe("No usable ledger day");
    expect(m.status).toContain("9 of 9 ledger days not usable");
  });
});

describe("health and headline in ledger mode", () => {
  const now = new Date("2026-11-28T12:00Z");

  it("draws cost, margin and All-in/day from the ledger only, never the meter", () => {
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    const legs: Legs = {
      ledger: ledger(70, "2026-11-26"),
      // A legacy billing leg is ignored in ledger mode.
      billing: {
        daily: [{ date: "2026-11-26", total: 99_999 }],
        summary: { costSource: "billing" },
      },
      // A fresh meter on the ledger basis still never supplies the headline.
      meter: {
        asOf: "2026-11-28T11:30:00Z",
        variableMarginPct: 64.26,
        basisVersion: LEDGER_BASIS,
      },
    };
    const health = healthFrames(legs, null, now);
    // Ledger-mode marker; the legacy branch of the union has no such frame.
    expect("costSource" in health && health.costSource).toEqual([
      { source: "ledger", basis: LEDGER_BASIS },
    ]);
    expect(health.cost.at(-1)).toMatchObject({ total: 500, gap: null });
    expect(health.cost.every((r) => r.total !== 99_999)).toBe(true);
    expect(health.cost.length).toBe(60);
    expect(health.variableMargin.at(-1)).toMatchObject({
      date: "2026-11-26T00:00:00Z",
      marginPct: 70,
      live: 0,
    });
    expect(health.variableMargin.some((r) => r.marginPct === 64.3)).toBe(false);
    expect(health.variableMarginSource).toEqual([
      { text: "7d settled · Nov 26", costTitle: "Cost vs revenue" },
    ]);
    expect(health.marginLive).toEqual([]);
    expect(health.estimates).toEqual([]);
    const headline = headlineFrames(legs, null, now);
    expect(headline.netCost).toEqual([
      { date: "2026-11-25T00:00:00Z", value: 500 },
      { date: "2026-11-26T00:00:00Z", value: 500 },
    ]);
  });

  it("shows unavailable, not $0, for an unread ledger or zero view rows", () => {
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    const old = ledger(3);
    old.margin = old.margin.map((m) => ({ ...m, currentBasis: false }));
    expect(
      healthFrames({ ledger: old }, null, now).variableMarginSource[0].costTitle
    ).toBe("Cost vs revenue");
    expect(headlineFrames({ ledger: old }, null, now).netCost).toEqual([
      { date: "2026-11-27T00:00:00Z", value: null },
    ]);
    for (const l of [
      undefined,
      { lines: [], margin: [] },
      { lines: ledger(70).lines, margin: [] },
    ]) {
      const health = healthFrames({ ledger: l }, null, now);
      expect(health.cost).toEqual([]);
      expect(health.variableMargin).toEqual([]);
      expect(health.variableMarginSource).toEqual([
        { text: "Ledger unavailable", costTitle: "Ledger unavailable" },
      ]);
      expect(health.marginStatus[0].text).toContain(
        "margin ledger unavailable"
      );
      expect(headlineFrames({ ledger: l }, null, now).netCost).toEqual([
        { date: "2026-11-27T00:00:00Z", value: null },
      ]);
    }
  });
});

function sources(read: SeriesSources["ledger"]): SeriesSources {
  return {
    query: vi.fn(async () => {
      throw new Error("PostHog not used here");
    }),
    shopify: vi.fn(),
    billing: vi.fn(async () => null),
    finops: vi.fn(async () => ({
      mrr: {},
      paying: {},
      payingCustomers: {},
      nonUsdPaying: {},
      refreshed: {},
    })),
    planCost: vi.fn(async () => ({
      plans: {},
      sttMeasured: {},
      saasMeasured: {},
      saasAnnualPartial: {},
      sttCash: {},
    })) as unknown as SeriesSources["planCost"],
    ledger: read,
  };
}

describe("the ledger leg", () => {
  const now = new Date("2026-11-28T12:00Z");
  afterEach(() => resetSeriesCache());

  it("is read for health in ledger mode and never in legacy mode", async () => {
    const read = vi.fn(async () => ledger(70));
    const meter = vi.fn(async () => ({
      asOf: "2026-11-28T11:30:00Z",
      variableMarginPct: 64.26,
      basisVersion: LEDGER_BASIS,
    }));
    const live = vi.fn(async () => null);
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    resetSeriesCache();
    const on = await seriesPayload("health", Promise.resolve(null), now, {
      ...sources(read),
      meter,
      live,
    });
    expect(read).toHaveBeenCalledWith("2026-11-28");
    // Ledger mode reads neither the meter nor the live splice.
    expect(meter).not.toHaveBeenCalled();
    expect(live).not.toHaveBeenCalled();
    expect(on.frames.cost.at(-1)).toMatchObject({ total: 500, gap: null });
    expect(on.frames.variableMarginSource).toEqual([
      { text: "7d settled · Nov 26", costTitle: "Cost vs revenue" },
    ]);
    expect(on.gaps.ledger).toBeUndefined();

    vi.stubEnv("OMI_TV_COST_SOURCE", "legacy");
    resetSeriesCache();
    read.mockClear();
    const off = await seriesPayload(
      "health",
      Promise.resolve(null),
      now,
      sources(read)
    );
    expect(read).not.toHaveBeenCalled();
    expect(off.gaps.ledger).toBeUndefined();
    expect(off.frames.costSource).toBeUndefined();
    expect(off.frames.cost.some((r) => r.costSource === "ledger")).toBe(false);
  });

  it("names an unreadable ledger instead of drawing $0", async () => {
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    resetSeriesCache();
    const read = vi.fn(async () => {
      throw new Error("boom");
    });
    const p = await seriesPayload(
      "health",
      Promise.resolve(null),
      now,
      sources(read)
    );
    expect(p.gaps.ledger).toBeTruthy();
    expect(p.frames.cost).toEqual([]);
    expect(p.frames.variableMargin).toEqual([]);
    expect(p.frames.variableMarginSource).toEqual([
      { text: "Ledger unavailable", costTitle: "Ledger unavailable" },
    ]);
  });

  it("replaces a good read with Ledger unavailable when margin_daily comes back empty", async () => {
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    resetSeriesCache();
    let current: LedgerHistory = ledger(70);
    const read = vi.fn(async () => current);
    const s = sources(read);
    const t0 = Date.parse("2026-11-28T09:00:00Z");
    const good = await seriesPayload(
      "health",
      Promise.resolve(null),
      new Date(t0),
      s
    );
    expect(good.frames.variableMarginSource).toEqual([
      { text: "7d settled · Nov 26", costTitle: "Cost vs revenue" },
    ]);
    // A successful read with spend rows but no view rows: not an outage, so the
    // cached good value is not kept.
    current = { lines: ledger(70).lines, margin: [] };
    const empty = await seriesPayload(
      "health",
      Promise.resolve(null),
      new Date(t0 + LEDGER_REFRESH_MS + 60_000),
      s
    );
    expect(read).toHaveBeenCalledTimes(2);
    expect(empty.frames.cost).toEqual([]);
    expect(empty.frames.variableMargin).toEqual([]);
    expect(empty.frames.variableMarginSource).toEqual([
      { text: "Ledger unavailable", costTitle: "Ledger unavailable" },
    ]);
  });
});

describe("ledger freshness and refresh", () => {
  afterEach(() => resetSeriesCache());

  it("dates freshness by the newest usable ledger day", () => {
    const l = ledger(5, "2026-11-26");
    l.margin[4] = { ...l.margin[4], complete: false }; // Nov 26 incomplete
    expect(ledgerThrough(l)).toBe("2026-11-25");
    expect(ledgerThrough(undefined)).toBeNull();
    const entry = {
      day: "2026-11-28",
      at: 0,
      value: {},
      complete: true,
      retryAt: 0,
      failures: 0,
    };
    expect(
      dataStatus([entry], 0, { through: ledgerThrough(l), usable: true }).text
    ).toBe("Nov 27 (UTC) · cost through Nov 25");
    expect(dataStatus([entry], 0, { through: null, usable: true }).text).toBe(
      "Nov 27 (UTC) · cost ledger: no usable day"
    );
    expect(dataStatus([entry], 0, { through: null, usable: false }).text).toBe(
      "Nov 27 (UTC) · cost ledger unavailable"
    );
    expect(dataStatus([entry], 0).text).toBe("Nov 27 (UTC)");
  });

  it("re-reads the ledger every LEDGER_REFRESH_MS all day; a failure backs off and keeps the last good value", async () => {
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    resetSeriesCache();
    // 09:00Z: the finops job has not loaded D−2 (Nov 26) yet.
    let current: LedgerHistory = ledger(70, "2026-11-25");
    let fail = false;
    const read = vi.fn(async () => {
      if (fail) throw new Error("BigQuery unavailable");
      return current;
    });
    const s = sources(read);
    const t0 = Date.parse("2026-11-28T09:00:00Z");
    const at = (ms: number) =>
      seriesPayload("health", Promise.resolve(null), new Date(t0 + ms), s);
    const min = 60_000;

    expect((await at(0)).frames.cost.at(-1)?.date).toBe("2026-11-25T00:00:00Z");
    expect(read).toHaveBeenCalledTimes(1);
    // Inside the interval: no re-read.
    await at(30 * min);
    expect(read).toHaveBeenCalledTimes(1);
    // D−2 lands; the next read past the interval picks it up.
    current = ledger(70, "2026-11-26");
    const t1 = LEDGER_REFRESH_MS + min;
    expect((await at(t1)).frames.cost.at(-1)?.date).toBe(
      "2026-11-26T00:00:00Z"
    );
    expect(read).toHaveBeenCalledTimes(2);
    // D−2 is in, and the ledger is still re-read: the producer publishes a
    // corrected run (Nov 26's margin revised) and the tile follows it.
    await at(t1 + LEDGER_REFRESH_MS - min);
    expect(read).toHaveBeenCalledTimes(2);
    current = ledger(70, "2026-11-26");
    current.margin[69] = { ...current.margin[69], variableMarginPct7d: 65 };
    const t2 = t1 + LEDGER_REFRESH_MS + min;
    expect((await at(t2)).frames.variableMargin.at(-1)?.marginPct).toBe(65);
    expect(read).toHaveBeenCalledTimes(3);

    // A failed re-read keeps the last good value and backs off 60 s, then 120 s.
    fail = true;
    const t3 = t2 + LEDGER_REFRESH_MS + min;
    const kept = await at(t3);
    expect(read).toHaveBeenCalledTimes(4);
    expect(kept.frames.variableMargin.at(-1)?.marginPct).toBe(65);
    await at(t3 + 30_000);
    expect(read).toHaveBeenCalledTimes(4);
    await at(t3 + 61_000);
    expect(read).toHaveBeenCalledTimes(5);
    await at(t3 + 61_000 + 90_000);
    expect(read).toHaveBeenCalledTimes(5);
    fail = false;
    const back = await at(t3 + 61_000 + 121_000);
    expect(read).toHaveBeenCalledTimes(6);
    expect(back.frames.variableMargin.at(-1)?.marginPct).toBe(65);
    // Recovered: the 45-minute cadence again, all day.
    await at(t3 + 61_000 + 121_000 + 30 * min);
    expect(read).toHaveBeenCalledTimes(6);
    await at(t3 + 61_000 + 121_000 + LEDGER_REFRESH_MS + min);
    expect(read).toHaveBeenCalledTimes(7);
  });
});

describe("settled plan allocation", () => {
  it("uses both matching costs and gaps an incomplete, duplicate or mixed run", () => {
    const day = "2026-11-26";
    const ledger: LedgerHistory = {
      lines: dayLines(day),
      margin: [marginDay(day, { variableCents: 30_000, allInCents: 50_000 })],
      plans: [
        {
          day,
          segment: "plus",
          runId: "run",
          component: "ledger_variable_total",
          usd: 250,
        },
        {
          day,
          segment: "plus",
          runId: "run",
          component: "ledger_all_in_total",
          usd: 400,
        },
        {
          day,
          segment: "unattributed",
          runId: "run",
          component: "ledger_variable_total",
          usd: 50,
        },
        {
          day,
          segment: "unattributed",
          runId: "run",
          component: "ledger_all_in_total",
          usd: 100,
        },
      ],
      planSegments: [
        { day, segment: "plus", mrrUsd: 30440 },
        { day, segment: "unattributed", mrrUsd: 0 },
      ],
    };
    const settled = ledgerAllInByDay(ledger);
    expect(settledLedgerPlans(ledger, settled).get(day)?.get("plus")).toEqual({
      variable: 25_000,
      allIn: 40_000,
      mrr: 30440,
    });

    const plans = ledger.plans!;
    const withSystem = {
      ...ledger,
      plans: [
        ...plans.slice(0, 2),
        ...plans.slice(2).map((row) => ({ ...row, usd: 0 })),
        ...plans.slice(2).map((row) => ({ ...row, segment: "system" })),
      ],
      planSegments: [
        ...ledger.planSegments!,
        { day, segment: "system", mrrUsd: 0 },
      ],
    };
    expect(
      settledLedgerPlans(withSystem, settled).get(day)?.get("system")
    ).toEqual({
      variable: 5_000,
      allIn: 10_000,
      mrr: 0,
    });
    const frames = healthFrames(
      { ledger: withSystem },
      null,
      new Date("2026-11-28T12:00:00Z")
    );
    expect(frames.marginByPlan).toEqual([
      expect.objectContaining({
        systemCost: 100,
        systemVariableCost: 50,
        unattributedCost: 0,
        unattributedVariableCost: 0,
      }),
    ]);

    for (const bad of [
      plans.slice(1),
      [plans[1], ...plans.slice(1)],
      [{ ...plans[0], runId: "other" }, ...plans.slice(1)],
      [{ ...plans[0], usd: 250.01 }, ...plans.slice(1)],
      [],
    ]) {
      expect(
        settledLedgerPlans({ ...ledger, plans: bad }, settled).has(day)
      ).toBe(false);
    }
  });
});

describe("Option A: fixedCloud guardrail and trial-adjusted variable margin", () => {
  it("exposes fixedCloud in headline and trialAdjustedMarginPct in variableMargin", () => {
    const d1 = "2026-11-25";
    const d2 = "2026-11-26";
    const ledger: LedgerHistory = {
      lines: [...dayLines(d1), ...dayLines(d2)],
      margin: [
        marginDay(d1, {
          variableUsd: 300,
          allInUsd: 500,
          fixedCloudUsd: 200,
          variableMarginPct7d: 35.0,
          trialAdjustedVariableMarginPct7d: 42.5,
          trialAdjustedVariableMarginPct: 41.2,
        }),
        marginDay(d2, {
          variableUsd: 300,
          allInUsd: 500,
          fixedCloudUsd: 200,
          variableMarginPct7d: 36.0,
          trialAdjustedVariableMarginPct7d: 43.8,
          trialAdjustedVariableMarginPct: 44.0,
        }),
      ],
    };
    const now = new Date("2026-11-28T12:00:00Z");
    const headline = headlineFrames({ ledger }, null, now);
    expect(headline.fixedCloud).toEqual([
      { date: "2026-11-25T00:00:00Z", value: 200 },
      { date: "2026-11-26T00:00:00Z", value: 200 },
    ]);
    const health = healthFrames({ ledger }, null, now);
    expect(health.variableMargin.at(-1)).toMatchObject({
      marginPct: 36,
      trialAdjustedMarginPct: 43.8,
      dayTrialAdjustedMarginPct: 44,
    });
  });

  it("shows the cash margin beside a null trial-adjusted one, never a borrowed value", () => {
    const l = ledger(9);
    // margin_daily nulls the trial-adjusted 7-day margin while any day in its
    // window has no trial credit; the reported margin still headlines.
    l.margin[8] = marginDay(days(9)[8], {
      trialAdjustedVariableMarginPct7d: null,
    });
    l.margin[7] = marginDay(days(9)[7], {
      trialAdjustedVariableMarginPct7d: 61.04,
    });
    const m = ledgerVariableMargin(l, { days: 60, targetPct: 50 });
    expect(m.headlineDay).toBe("2026-11-26");
    expect(m.rows.at(-1)).toMatchObject({
      marginPct: 70,
      trialAdjustedMarginPct: null,
    });
    expect(m.rows.at(-2)).toMatchObject({ trialAdjustedMarginPct: 61 });
    expect(m.source).toBe("7d settled · Nov 26");
    expect(m.status).toContain(
      "headline 2026-11-26: variable 70.0%, trial-adjusted —, all-in 50.0%"
    );
  });

  it("carries gcp_one_time as a memo tooltip field, in no group and no total", () => {
    const l = ledger(2);
    const [d0, d1] = days(2);
    l.lines.push(line(d1, "gcp_one_time", 900, "memo"));
    const rows = ledgerCostFrame(l, 2);
    expect(rows[0].gcpOneTimeMemo).toBeNull();
    expect(rows[1]).toMatchObject({
      gap: null,
      gcpOneTimeMemo: 900,
      allInTotal: 500,
      variableTotal: 300,
      gcpFixed: 120,
      prodSaas: 35,
      otherFixed: 15,
    });
    expect(rows.map((r) => r.date)).toEqual(
      [d0, d1].map((d) => `${d}T00:00:00Z`)
    );
  });

  it("excludes saas_* when falling back without margin_daily.fixed_cloud_usd", () => {
    const day = "2026-11-26";
    // dayLines has 120 gcp:app_engine + 30 infra_non_gcp (= 150) plus 50 saas_* (= 200 total fixed)
    const ledger: LedgerHistory = {
      lines: dayLines(day),
      margin: [marginDay(day, { variableUsd: 300, allInUsd: 500 })],
    };
    const now = new Date("2026-11-28T12:00:00Z");
    const headline = headlineFrames({ ledger }, null, now);
    // Fallback sums only permitted fixed cloud lines (150), never saas_* (50).
    expect(headline.fixedCloud).toEqual([
      { date: "2026-11-26T00:00:00Z", value: 150 },
    ]);
  });

  it("leaves fixedCloud unavailable (never $0) when fixed_cloud_usd is absent and no permitted lines exist", () => {
    const day = "2026-11-26";
    const ledger: LedgerHistory = {
      lines: [
        line(day, "llm_openai", 300, "variable"),
        line(day, "saas_product_runtime", 200, "fixed"),
      ],
      margin: [marginDay(day, { variableUsd: 300, allInUsd: 500 })],
    };
    const now = new Date("2026-11-28T12:00:00Z");
    const headline = headlineFrames({ ledger }, null, now);
    // Not a headline stat anymore, so a missing day is an empty frame, never $0.
    expect(headline.fixedCloud).toEqual([]);
    expect(headline.softwareProfit).toEqual([
      { date: "2026-11-27T00:00:00Z", value: null },
    ]);
  });
});

describe("monthly software profit, trial-adjusted", () => {
  const profitLines = (day: string) => [
    line(day, "llm_openai", 80, "variable"),
    line(day, "gcp:app_engine", 20, "fixed"),
    line(day, "saas_product_runtime", 10, "memo"),
    line(day, "saas_posthog", 5, "memo"),
    line(day, "gcp_vertex_provisioned_throughput", 100, "memo"),
    {
      ...line(day, "stt_modulate_modelled", 50, "memo"),
      basisClass: "crosscheck" as const,
    },
  ];

  function profitLedger(n = 7, over: Partial<LedgerMarginDay> = {}) {
    const ds = days(n, "2026-11-26");
    return {
      lines: ds.flatMap((d) => profitLines(d)),
      margin: ds.map((d) =>
        marginDay(d, {
          variableUsd: 80,
          allInUsd: 100,
          revenueDayUsd: 200,
          mrrUsd: 6088,
          trialCreditUsdDay: 50,
          ...over,
        })
      ),
    };
  }

  it("computes Real Prod COGS and the 7-day profit when the view columns are null", () => {
    const l = profitLedger();
    const metrics = softwareProfitMetrics(l);
    const last = metrics.get("2026-11-26")!;
    // in-all-in 100 + Product SaaS 10 + PostHog 5. PT and the cross-check stay out.
    expect(last.realProdCogsUsd).toBeCloseTo(115, 6);
    expect(last.realProdCogsUsd7d).toBeCloseTo(115, 6);
    // (250 − 115) × 30.44
    expect(last.monthlySoftwareProfitUsd).toBeCloseTo(4109.4, 6);
    expect(last.monthlySoftwareProfitUsd7d).toBeCloseTo(4109.4, 6);
    expect(last.monthlySoftwareProfitMedianUsd7d).toBeCloseTo(4109.4, 6);
    // 100 × (1 − 115 / 250)
    expect(last.trialAdjustedGrossMarginPct).toBeCloseTo(54, 6);
    expect(last.trialAdjustedGrossMarginPct7d).toBeCloseTo(54, 6);
    expect(last.trialAdjustedGrossMarginMedianPct7d).toBeCloseTo(54, 6);

    const rows = ledgerCostFrame(l, 7);
    expect(rows.at(-1)).toMatchObject({
      gap: null,
      prodSaas: 15,
      allInTotal: 100,
      realProdCogs: 115,
      revenuePerDay: 200,
      trialAdjustedRevenuePerDay: 250,
    });
    const tile = ledgerVariableMargin(l, { days: 60, targetPct: 50 });
    expect(tile.rows.at(-1)).toMatchObject({
      profitPerMonth: 4109,
      grossMarginPct: 54,
    });
    const headline = headlineFrames(
      { ledger: l },
      null,
      new Date("2026-11-28T12:00:00Z")
    );
    expect(headline.softwareProfit.at(-1)).toMatchObject({
      date: "2026-11-26T00:00:00Z",
      value: expect.closeTo(4109.4, 6),
    });
    expect(ledgerSoftwareProfitByDay(l).get("2026-11-26")).toBeCloseTo(
      4109.4,
      6
    );
  });

  it("keeps a view column when the view has already published it", () => {
    const l = profitLedger(7, { monthlySoftwareProfitUsd7d: 999 });
    expect(
      softwareProfitMetrics(l).get("2026-11-26")?.monthlySoftwareProfitUsd7d
    ).toBe(999);
    expect(ledgerSoftwareProfitByDay(l).get("2026-11-26")).toBe(999);
  });

  it("puts the headline basis the view names on the Sw profit/mo health stat", () => {
    const l = profitLedger(7, {
      monthlySoftwareProfitUsd7d: 999,
      prepaidBasisMonthlySoftwareProfitUsd7d: 5964.65,
      prepaidBasisGrossMarginPct7d: 4.712,
      profitHeadlineBasisVersion: "2026-12-18.1",
    });
    expect(ledgerSoftwareProfitByDay(l).get("2026-11-26")).toBe(5964.65);
  });

  it("leaves the 7-day profit null when one day in the window has no trial credit", () => {
    const l = profitLedger(8);
    l.margin[7] = marginDay("2026-11-26", {
      variableUsd: 80,
      allInUsd: 100,
      revenueDayUsd: 200,
      trialCreditUsdDay: null,
    });
    const last = softwareProfitMetrics(l).get("2026-11-26")!;
    expect(last.monthlySoftwareProfitUsd).toBeNull();
    expect(last.monthlySoftwareProfitUsd7d).toBeNull();
    expect(last.trialAdjustedGrossMarginPct7d).toBeNull();
    // The day before still has a complete window of its own.
    expect(
      softwareProfitMetrics(l).get("2026-11-25")?.monthlySoftwareProfitUsd7d
    ).toBeCloseTo(4109.4, 6);
    const tile = ledgerVariableMargin(l, { days: 60, targetPct: 50 });
    expect(tile.rows.at(-1)?.profitPerMonth).toBeNull();
  });
});
