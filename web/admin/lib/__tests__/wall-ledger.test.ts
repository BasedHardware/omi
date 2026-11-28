import { afterEach, describe, expect, it, vi } from "vitest";
import {
  LEDGER_BASIS,
  LEDGER_MARGIN_QUERY,
  LEDGER_SPEND_QUERY,
  LedgerHistory,
  LedgerLine,
  LedgerMarginDay,
  parseLedgerLines,
  parseMarginDaily,
} from "../services/finops-ledger";
import {
  LEDGER_METER_BASIS,
  ledgerAllInByDay,
  ledgerCostFrame,
  ledgerDayGap,
  ledgerGroup,
  ledgerVariableMargin,
  tvCostSource,
} from "../wall-ledger";
import {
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
  it("applies the contract read rule, bounded and parameterized", () => {
    for (const q of [LEDGER_SPEND_QUERY, LEDGER_MARGIN_QUERY]) {
      expect(q).toContain("DATE_SUB(@today, INTERVAL @days DAY)");
      expect(q).not.toMatch(/SELECT \*/);
    }
    expect(LEDGER_SPEND_QUERY).toContain("status != 'provisional'");
    expect(LEDGER_SPEND_QUERY).toContain(
      "QUALIFY run_id = FIRST_VALUE(run_id) OVER (\n    PARTITION BY date, source ORDER BY computed_at DESC, run_id DESC)"
    );
    expect(LEDGER_MARGIN_QUERY).toContain("omi_finops.margin_daily");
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
    expect(g("infra_non_gcp", "fixed")).toBe("saasInfra");
    for (const saas of [
      "saas_product_runtime",
      "saas_engineering_tooling",
      "saas_unknown",
      "saas_posthog",
      "saas_new_class",
    ])
      expect(g(saas, "fixed")).toBe("saasInfra");
    expect(g("saas_company_overhead", "memo")).toBeNull();
    expect(g("saas_one_time", "memo")).toBeNull();
    // A removed line is unknown now: its flags place it.
    expect(g("saas_tooling", "fixed")).toBe("saasInfra");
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
      saasInfra: 80,
      otherFixed: null,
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
      "otherFixed",
    ].reduce((s, k) => s + ((last[k] as number | null) ?? 0), 0);
    expect(stacked).toBeCloseTo(last.allInTotal as number, 6);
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
      "incomplete (billing_export, llm_openai or saas_product_runtime missing)",
      "no ledger rows",
      null,
    ]);
    for (const r of rows.slice(0, 3))
      for (const k of ["gcpUsage", "llm", "total", "variableTotal", "openai"])
        expect(r[k]).toBeNull();
    // Revenue is not a cost basis: an old-method cost day keeps its revenue.
    expect(rows[0].revenuePerDay).toBe(1000);
    expect(Array.from(ledgerAllInByDay(l).keys())).toEqual([days(4)[3]]);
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
  const fresh = (basisVersion: string | null) => ({
    asOf: "2026-11-28T11:00:00Z",
    variableMarginPct: 64.26,
    basisVersion,
  });

  it("headlines the latest complete day's reported 7-day margin", () => {
    const l = ledger(9);
    const ds = days(9);
    // The newest day has no complete week yet: the headline is the day before.
    l.margin[8] = marginDay(ds[8], { variableMarginPct7d: null });
    l.margin[7] = marginDay(ds[7], {
      variableMarginPct7d: 66.66,
      allInMarginPct7d: 44.44,
    });
    const m = ledgerVariableMargin(l, null, false, opts);
    expect(m.headlineDay).toBe(ds[7]);
    expect(m.rows.at(-1)).toMatchObject({
      date: `${ds[7]}T00:00:00Z`,
      marginPct: 66.7,
      allInMarginPct: 44.4,
      live: 0,
      costPerMonth: 9132,
      mrr: 30440,
      goalCost: 15220,
    });
    expect(m.source).toBe("Settled · Nov 25");
  });

  it("gates the hourly meter on freshness and the ledger basis", () => {
    const l = ledger(9);
    const on = ledgerVariableMargin(l, fresh(LEDGER_METER_BASIS), true, opts);
    expect(on.meterHeadline).toBe(true);
    expect(on.rows.at(-1)).toMatchObject({ marginPct: 64.3, live: 1 });
    expect(on.source).toBe("Hourly meter · 11-28 11:00Z");

    const old = ledgerVariableMargin(l, fresh("2026-11-13.1"), true, opts);
    expect(old.meterHeadline).toBe(false);
    expect(old.rows.at(-1)?.live).toBe(0);
    expect(old.source).toBe(
      `Settled · Nov 26 · meter basis 2026-11-13.1 ≠ ${LEDGER_METER_BASIS}`
    );
    const none = ledgerVariableMargin(l, fresh(null), true, opts);
    expect(none.source).toContain("meter basis none");

    const stale = ledgerVariableMargin(
      l,
      fresh(LEDGER_METER_BASIS),
      false,
      opts
    );
    expect(stale.meterHeadline).toBe(false);
    expect(stale.source).toBe("Settled · Nov 26 · meter stale");
    expect(stale.status).toContain("Margin meter stale since");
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
    const m = ledgerVariableMargin(l, null, false, opts);
    expect(m.headlineDay).toBeNull();
    expect(m.rows.every((r) => r.marginPct == null)).toBe(true);
    expect(m.source).toBe("No complete ledger week");
    expect(m.status).toContain("9 of 9 ledger days old method or incomplete");
  });
});

describe("health and headline in ledger mode", () => {
  const now = new Date("2026-11-28T12:00Z");

  it("draws cost, margin and All-in/day from the ledger only", () => {
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    const legs: Legs = {
      ledger: ledger(70, "2026-11-26"),
      // A legacy billing leg is ignored in ledger mode.
      billing: {
        daily: [{ date: "2026-11-26", total: 99_999 }],
        summary: { costSource: "billing" },
      },
      meter: {
        asOf: "2026-11-28T11:30:00Z",
        variableMarginPct: 64.26,
        basisVersion: "2026-11-13.1",
      },
    };
    const health = healthFrames(legs, null, now);
    expect(health.cost.at(-1)).toMatchObject({ total: 500, gap: null });
    expect(health.cost.every((r) => r.total !== 99_999)).toBe(true);
    expect(health.cost.length).toBe(60);
    expect(health.variableMargin.at(-1)).toMatchObject({
      marginPct: 70,
      live: 0,
    });
    expect(health.variableMarginSource[0].text).toContain(
      "meter basis 2026-11-13.1"
    );
    expect(health.estimates).toEqual([]);
    const headline = headlineFrames(legs, null, now);
    expect(headline.netCost).toEqual([
      { date: "2026-11-25T00:00:00Z", value: 500 },
      { date: "2026-11-26T00:00:00Z", value: 500 },
    ]);
  });

  it("shows All-in/day unavailable, not $0, without a renderable ledger day", () => {
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    const old = ledger(3);
    old.margin = old.margin.map((m) => ({ ...m, currentBasis: false }));
    const headline = headlineFrames({ ledger: old }, null, now);
    expect(headline.netCost).toEqual([
      { date: "2026-11-27T00:00:00Z", value: null },
    ]);
    const health = healthFrames({}, null, now);
    expect(health.cost).toEqual([]);
    expect(health.variableMarginStatus[0].text).toContain(
      "margin ledger unavailable"
    );
  });
});

describe("the ledger leg", () => {
  const now = new Date("2026-11-28T12:00Z");
  function src(read: SeriesSources["ledger"]): SeriesSources {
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
  afterEach(() => resetSeriesCache());

  it("is read for health in ledger mode and never in legacy mode", async () => {
    const read = vi.fn(async () => ledger(70));
    vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
    resetSeriesCache();
    const on = await seriesPayload(
      "health",
      Promise.resolve(null),
      now,
      src(read)
    );
    expect(read).toHaveBeenCalledWith("2026-11-28");
    expect(on.frames.cost.at(-1)).toMatchObject({ total: 500, gap: null });
    expect(on.gaps.ledger).toBeUndefined();

    vi.stubEnv("OMI_TV_COST_SOURCE", "legacy");
    resetSeriesCache();
    read.mockClear();
    const off = await seriesPayload(
      "health",
      Promise.resolve(null),
      now,
      src(read)
    );
    expect(read).not.toHaveBeenCalled();
    expect(off.gaps.ledger).toBeUndefined();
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
      src(read)
    );
    expect(p.gaps.ledger).toBeTruthy();
    expect(p.frames.cost).toEqual([]);
    expect(p.frames.variableMargin).toEqual([]);
  });
});
