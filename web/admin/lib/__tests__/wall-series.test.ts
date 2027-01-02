import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computeWall, WallPayload, WallSources } from "../wall-metrics";
import {
  assembleSeries,
  BAD_MARK,
  COHORT_WEEKS,
  CURVE_MARK,
  GOOD_MARK,
  headlineDelta,
  GROWTH_WEEKS,
  growthFrames,
  MARGIN_DAYS,
  MARGIN_PLANS,
  marginFrames,
  resetSeriesCache,
  Row,
  SeriesName,
  seriesPayload,
  SeriesSources,
  STORE_FAIL_LIMIT,
  UNIT_DAYS,
  warmSeries,
  funnelFrames,
  headlineFrames,
  revenueFrames,
} from "../wall-series";
import type { FinopsHistory } from "../wall-finops";
import { resetWallCache, wallPayload } from "../wall-cache";
import {
  LEASE_MS,
  memorySeriesStore,
  mergeLegDoc,
  readThroughStore,
  SeriesStore,
} from "../wall-series-store";
import { isoDay, shiftDay, utcDay } from "../qualified-activity";
import {
  INFRA_AS_OF,
  INFRA_MONTHLY_USD,
  MARGIN_DAYS_PER_MONTH,
  OPENROUTER_DAILY_USD,
  PINECONE_DAILY_USD,
  STRIPE_FEES_MONTHLY_USD,
  STT_MONTHLY_USD,
  VARIABLE_MARGIN_TARGET,
} from "../wall-cost";
import {
  carryBookGaps,
  HEALTH_COST_DAYS,
  parseMeterTile,
} from "../wall-finops";
import { WallSourceError } from "../wall-source-error";

const now = new Date("2026-10-15T12:00Z");
const end = utcDay(now);
// 26 periods are read; those starting before mobile telemetry (2026-05-04) are hidden.
const VISIBLE_WEEKS = 23;
const stamp = (rows: unknown[][]) =>
  Object.assign(rows, { sourceRefreshedAt: now.toISOString() });

/** One synthetic population, answered in each query's own row shape. */
async function query(sql: string) {
  if (sql.includes("__churned"))
    return stamp([
      [0, "macos", 12, 30, 5, 3],
      [0, "ios", 20, 60, 9, 6],
      [0, "integrations", 2, 2, 1, 0],
      [0, "__churned", 7, 0, 0, 0],
      [0, "__days_1", 20, 0, 0, 0],
      [0, "__days_7", 14, 0, 0, 0],
      [0, "__fgdays_1", 10, 0, 0, 0],
      [0, "__fgdays_7", 30, 0, 0, 0],
    ]);
  if (sql.includes("spans")) {
    // Every daily offset the query asks for.
    const offsets = /ARRAY JOIN \[([\d,]+)\]/.exec(sql)![1].split(",");
    return stamp(offsets.map((o) => [Number(o), 1000 - Number(o)]));
  }
  if (sql.includes("active_weeks"))
    return stamp([
      [0, 0, 100, 60],
      [0, 1, 80, 30],
      [1, 0, 120, 70],
    ]);
  if (sql.includes("denominator,countIf"))
    return stamp(
      [0, 1].flatMap((p) => [
        [p, "macos", 10, 4, 2, 6, 1, 3, 5],
        [p, "ios", 20, 2, 1, 18, 3, 4, 6],
      ])
    );
  if (sql.includes("countIf(eligible)"))
    return stamp([0, 1].map((p) => [p, "macos", 10, 7]));
  if (sql.includes("'No capture') segment"))
    return stamp([
      ["Omi pendant", 8, 6],
      ["Phone mic only", 12, 5],
      ["No capture", 10, 1],
      ["Limitless", 0, 0],
    ]);
  if (sql.includes("marker_rows"))
    return stamp(
      [0, 1, 2, 3, 4, 5].flatMap((p) => [
        [p, "macos", 12, 9],
        [p, "ios", 20, 9],
        [p, "integrations", 2, 9],
      ])
    );
  return stamp([[0, "macos", 3]]);
}
const billingDays = Array.from({ length: 90 }, (_, i) => ({
  date: isoDay(shiftDay(end, -91 + i)),
  total: 100 + i,
  components: { gcpInfra: 60, vertexLlm: 20 + i, openai: 10, anthropic: 10 },
}));
const billing = async () => ({
  daily: billingDays,
  generatedAt: now.getTime(),
  summary: { costSource: "billing", partial: true },
});
const shopify = async () => ({
  units: 7,
  hardwareUsd: 700,
  prepayUsd: 50,
  unmappedLines: 0,
});
const finopsMrr = Object.fromEntries(
  Array.from({ length: 40 }, (_, i) => [
    isoDay(shiftDay(end, -40 + i)),
    { unlimited: 500 + i, plus: 400 },
  ])
);
const finopsHistory = {
  mrr: finopsMrr,
  paying: Object.fromEntries(Object.keys(finopsMrr).map((day) => [day, 1_500])),
  payingCustomers: Object.fromEntries(
    Object.keys(finopsMrr).map((day) => [day, 1_480])
  ),
  nonUsdPaying: Object.fromEntries(
    Object.keys(finopsMrr).map((day) => [day, 0])
  ),
  refreshed: Object.fromEntries(
    Object.keys(finopsMrr).map((day) => [day, `${day}T14:36:00Z`])
  ),
};
function sources(): SeriesSources & WallSources {
  return {
    query: vi.fn(query),
    shopify: vi.fn(shopify),
    billing: vi.fn(billing),
    stripe: async () => ({
      usd: 1000,
      byPlan: { unlimited: 600, plus: 400 },
      partial: false,
      unmappedProducts: 0,
      unsupportedItems: 0,
    }),
    finops: vi.fn(async () => finopsHistory),
    planCost: vi.fn(async () => ({
      plans: {},
      sttMeasured: {},
      saasMeasured: {},
      saasAnnualPartial: {},
      sttCash: {},
    })),
    fees: vi.fn(async () => ({ fees: {}, foreign: {} })),
  };
}
const value = (wall: WallPayload, id: string) =>
  wall.metrics.find((m) => m.id === id)!;
/** Cost-active users per day for the cost-per-user series (David 2026-11-02):
 * a flat count on every day of the 80-day window the 30-day means read. */
const ACTIVE_PER_DAY = 1000;
function withActiveUsers(
  s: ReturnType<typeof sources>,
  perDay = ACTIVE_PER_DAY
) {
  s.planCost = vi.fn(async () => ({
    plans: Object.fromEntries(
      Array.from({ length: 80 }, (_, k) => [
        isoDay(shiftDay(end, -k)),
        { basic: { usd: 1, users: perDay, varUsd: 0, varUsers: 0 } },
      ])
    ),
    sttMeasured: {},
    saasMeasured: {},
    saasAnnualPartial: {},
    sttCash: {},
  }));
  return s;
}

async function all(snapshot: WallPayload | null, s = sources()) {
  const out = {} as Record<SeriesName, Record<string, Row[]>>;
  for (const name of [
    "headline",
    "growth",
    "activation",
    "retention",
    "revenue",
    "health",
  ] as const)
    out[name] = (
      await seriesPayload(name, Promise.resolve(snapshot), now, s)
    ).frames;
  return out;
}

beforeEach(() => {
  // The pre-ledger all-in model (`OMI_TV_COST_SOURCE=legacy`, the rollback);
  // ledger mode is covered by wall-ledger.test.ts.
  vi.stubEnv("OMI_TV_COST_SOURCE", "legacy");
  resetSeriesCache();
  resetWallCache();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
});

describe("v3 series agree with the v2 snapshot", () => {
  it("capture-source segments cover the activation cohort", async () => {
    const s = sources();
    const wall = await computeWall(s, now);
    const f = await all(wall, s);
    const rate = value(wall, "activation.rate");
    const rows = f.activation.sources;
    // Largest group first.
    expect(rows.map((r) => r.source)).toEqual([
      "Phone mic · 12",
      "No capture · 10",
      "Omi pendant · 8",
    ]);
    expect(rows.reduce((n, r) => n + Number(r.people), 0)).toBe(
      rate.denominator
    );
    expect(rows.at(-1)?.activation).toBe(75);
  });

  it("every chart's latest point is the stat above it", async () => {
    const s = withActiveUsers(sources());
    const wall = await computeWall(s, now);
    const f = await all(wall, s);
    const wau = value(wall, "growth.wau");
    expect(f.growth.weekly.at(-1)).toMatchObject({
      date: `${isoDay(shiftDay(end, -1))}T00:00:00Z`,
      total: wau.value,
      macos: wau.split.macos,
      mobile: wau.split.mobile,
      other: wau.split.other,
      mcp: wau.split.mcp,
    });
    expect(f.activation.activation.at(-1)?.total).toBe(
      value(wall, "activation.rate").value
    );
    expect(f.activation.capture.at(-1)?.total).toBe(
      value(wall, "activation.capture_week1_share").value
    );
    expect(f.retention.established.at(-1)?.total).toBeCloseTo(
      value(wall, "retention.established_week").value!,
      1
    );
    expect(f.retention.retained.at(-1)?.total).toBeCloseTo(
      value(wall, "retention.if_activated").value!,
      1
    );
    // The stat is the FinOps book now; the chart's last point is that book's
    // snapshot day, not a live-read point.
    expect(f.revenue.mrr.at(-1)).toMatchObject({
      total: value(wall, "revenue.mrr").value,
      unlimited: finopsMrr[isoDay(shiftDay(end, -1))].unlimited,
      plus: 400,
      source: "FinOps book",
    });
    expect(f.revenue.arpmau.at(-1)?.arpmau).toBeCloseTo(
      value(wall, "revenue.arpmau").value!,
      2
    );
    expect(f.revenue.hardware.at(-1)?.hardwareUsd).toBe(
      value(wall, "revenue.hardware_usd_week").value
    );
    expect(f.revenue.hardware.at(-1)?.units).toBe(
      value(wall, "revenue.hardware_units_week").value
    );
    expect(f.health.cost.at(-1)?.total).toBe(value(wall, "cost.net_day").value);
    // Cost per cost-active user (David 2026-11-02), not the MAU stat: the same
    // 30-day cost over twice the users is half the figure.
    const perUser = f.health.costPerMau.at(-1)!.costPerMau as number;
    expect(perUser).toBeGreaterThan(0);
    resetSeriesCache(); // the doubled-users run must refill its planCost leg
    const doubled = await all(
      wall,
      withActiveUsers(sources(), ACTIVE_PER_DAY * 2)
    );
    expect(doubled.health.costPerMau.at(-1)!.costPerMau as number).toBeCloseTo(
      perUser / 2,
      6
    );
    for (const [key, id] of [
      ["wau", "growth.wau"],
      ["dau", "engagement.dau"],
      ["mau", "engagement.mau"],
      ["activation", "activation.rate"],
      ["retained", "retention.if_activated"],
      ["netCost", "cost.net_day"],
      ["mrr", "revenue.mrr"],
    ] as const)
      expect(f.headline[key].at(-1)?.value).toBeCloseTo(
        value(wall, id).value!,
        2
      );
    expect(f.headline.costPerMau.at(-1)?.value).toBeCloseTo(perUser, 6);
    // Prior rows are the snapshot's own prior period.
    expect(f.headline.wau[0].value).toBe(wau.prev);
  });

  it("reports rate changes in percentage points and counts/money in relative %", () => {
    const rows = (prior: number, current: number) => [
      { date: "a", value: prior },
      { date: "b", value: current },
    ];
    expect(headlineDelta("activation", rows(30, 36.6))).toMatchObject({
      unit: "pp",
      delta: expect.closeTo(6.6, 6),
      tone: "good",
      text: `▲\u00a06.6\u00a0pp${GOOD_MARK}`, // never wraps in a narrow strip
    });
    expect(headlineDelta("wau", rows(4000, 3600))).toMatchObject({
      unit: "%",
      delta: -10,
      tone: "bad",
      text: `▼\u00a010.0%${BAD_MARK}`,
    });
    // Cost up is bad; flat is neutral; one row has no prior.
    expect(headlineDelta("netCost", rows(2000, 2500)).tone).toBe("bad");
    expect(headlineDelta("costPerMau", rows(7, 7)).text).toBe("■\u00a00.0%");
    expect(headlineDelta("mrr", [{ date: "b", value: 1 }]).text).toBe(
      "history gap"
    );
    expect(headlineDelta("arpmau", [{ date: "b", value: 1 }]).text).toBe(
      "history gap"
    );
    expect(headlineDelta("mrr", rows(0, 10)).text).toBe("no prior");
    expect(headlineDelta("wau", [{ date: "b", value: 1 }]).text).toBe(
      "no prior"
    );
    expect(headlineDelta("arpmau", [{ date: "b", value: null }]).text).toBe(
      "—"
    );
  });

  it("keeps every stat slot when a value is missing, so strips stay aligned", async () => {
    const s = sources();
    const f = await all(null, s);
    for (const key of [
      "wau",
      "dau",
      "mau",
      "activation",
      "capture",
      "retained",
      "established",
      "mrr",
      "arpmau",
      "hardware",
      "netCost",
      "costPerMau",
    ])
      expect(f.headline[key].length, key).toBeGreaterThan(0);
    const strip = f.headline.strip_retention[0];
    expect(Object.values(strip)).toHaveLength(2);
  });

  it("serves one delta strip per column from the headline pairs", async () => {
    const s = sources();
    const wall = await computeWall(s, now);
    const f = await all(wall, s);
    const wau = value(wall, "growth.wau");
    const strip = f.headline.strip_growth[0];
    expect(Object.keys(strip)).toEqual(["wau", "dau", "mau"]);
    expect(strip.wau).toBe(headlineDelta("wau", f.headline.wau).text);
    expect(f.headline.deltas.find((d) => d.key === "wau")?.delta).toBeCloseTo(
      (100 * (wau.value! - wau.prev!)) / wau.prev!
    );
    expect(Object.keys(f.headline.strip_activation[0])).toEqual([
      "activation",
      "capture",
    ]);
    expect(f.headline.deltas.find((d) => d.key === "activation")?.unit).toBe(
      "pp"
    );
  });

  it("computes the same latest values from series queries alone, without the snapshot", async () => {
    const s = sources();
    const wall = await computeWall(s, now);
    resetSeriesCache();
    const f = await all(null, s);
    expect(f.growth.weekly.at(-1)?.total).toBe(value(wall, "growth.wau").value);
    expect(f.growth.weekly.at(-1)?.macos).toBe(
      value(wall, "growth.wau").split.macos
    );
  });

  it("reads 26 weekly growth periods, hides pre-telemetry weeks, conserves accounting and reuses snapshot cohorts", async () => {
    const s = sources();
    const wall = await computeWall(s, now);
    const f = await all(wall, s);
    const weeks = f.growth.weekly;
    expect(GROWTH_WEEKS).toBe(26);
    expect(String(weeks[0].date) >= "2026-05-10").toBe(true);
    expect(weeks).toHaveLength(VISIBLE_WEEKS);
    expect(new Set(weeks.map((w) => w.date)).size).toBe(VISIBLE_WEEKS);
    expect([...weeks].map((w) => w.date).sort()).toEqual(
      weeks.map((w) => w.date)
    );
    // A week whose prior week starts before full telemetry has no accounting
    // (its "lost" count would be undercounted and the quick ratio inflated).
    const priorStart = (w: (typeof weeks)[number]) =>
      new Date(Date.parse(String(w.date)) - 13 * 86_400_000)
        .toISOString()
        .slice(0, 10);
    const unaccounted = weeks.filter((w) => priorStart(w) < "2026-05-04");
    expect(unaccounted.length).toBeGreaterThan(0);
    for (const w of unaccounted) {
      expect(w.quickRatio).toBeNull();
      expect(w.churned).toBeNull();
      expect(w.new).toBeNull();
      expect(w.total).not.toBeNull();
    }
    for (const w of weeks.slice(0, -6)) {
      if (priorStart(w) < "2026-05-04") continue;
      expect(Number(w.new) + Number(w.resurrected) + Number(w.retained)).toBe(
        w.total
      );
      expect(w.quickRatio).toBeCloseTo(
        (Number(w.new) + Number(w.resurrected)) / 7,
        2
      );
    }
    // Power users: foreground/MCP days (10 of 40), not all qualified days.
    expect(f.growth.power[0]).toMatchObject({ days: "1d", "This week": 25 });
    // Cohorts: periods 0–5 are the snapshot trend, 6–11 the history read.
    expect(f.activation.activation).toHaveLength(COHORT_WEEKS);
    const cohortSql = (s.query as ReturnType<typeof vi.fn>).mock.calls.filter(
      ([sql]) => String(sql).includes("denominator,countIf")
    );
    // Snapshot: 3 maturities × 3 chunks + true-new 3; series: 2 histories × 3 chunks.
    expect(cohortSql).toHaveLength(12 + 6);
    // One frame per cohort age, nine week rows each; the field name carries
    // the age as invisible marks (the board's ramp matcher).
    const newest = f.retention.cohort_0;
    expect(newest).toHaveLength(9);
    expect(newest[1]).toHaveProperty("week", 1);
    const [label] = Object.keys(newest[0]).filter((k) => k !== "week");
    expect(label).toMatch(/^[A-Z][a-z]{2} \d+$/);
    const older = Object.keys(f.retention.cohort_2[0]).find(
      (k) => k !== "week"
    );
    expect(older?.endsWith(CURVE_MARK.repeat(2))).toBe(true);
    expect(older?.slice(0, -2)).not.toContain(CURVE_MARK);
  });

  it("lists sourceless wall metrics as compact coverage gaps", async () => {
    const s = sources();
    const wall = await computeWall(s, now);
    const gaps = assembleSeries("headline", {}, wall, now).gaps;
    expect(gaps.map((g) => g.metric)).toEqual([
      "Crash-free (macOS)",
      "Positive answers",
      "Payer churn",
      "Activated → paid",
      "Gross margin",
    ]);
    expect(gaps.every((g) => g.reason && !String(g.reason).includes(";"))).toBe(
      true
    );
    expect(gaps.every((g) => String(g.missing).length <= 24)).toBe(true);
  });

  it("draws unit economics daily from the first FinOps book day and compares per-user stats a week back", async () => {
    const s = withActiveUsers(sources());
    // The book starts 20 days ago, like FinOps' 2026-09-18 start.
    s.finops = vi.fn(async () => ({
      mrr: Object.fromEntries(
        Object.entries(finopsMrr).filter(
          ([day]) => day >= isoDay(shiftDay(end, -20))
        )
      ),
      paying: finopsHistory.paying,
      payingCustomers: finopsHistory.payingCustomers,
      nonUsdPaying: finopsHistory.nonUsdPaying,
      refreshed: finopsHistory.refreshed,
    }));
    const wall = await computeWall(s, now);
    const f = await all(wall, s);
    const days = (rows: Row[]) => rows.map((r) => String(r.date).slice(0, 10));
    const daily = (from: number, to: number) =>
      Array.from({ length: from - to + 1 }, (_, i) =>
        isoDay(shiftDay(end, -from + i))
      );
    // Each point uses the book snapshotted that day, so the first point is
    // the book's first day; nothing is drawn (or zero) before it.
    expect(days(f.revenue.arpmau)).toEqual(daily(20, 1));
    expect(days(f.health.costPerMau)).toEqual(daily(UNIT_DAYS, 2));
    // Every daily point has its own 30-day MAU read (seven offsets per read).
    for (const r of f.revenue.arpmau) expect(r.mau).toBeGreaterThan(0);
    expect(s.query).toHaveBeenCalledWith(
      expect.stringContaining("ARRAY JOIN [0,1,2,3,4,5,6]")
    );
    // Per user and cost / user priors: the point seven days earlier.
    expect(f.headline.arpmau[0].date).toBe(
      `${isoDay(shiftDay(end, -8))}T00:00:00Z`
    );
    expect(f.headline.costPerMau).toEqual([
      {
        date: `${isoDay(shiftDay(end, -9))}T00:00:00Z`,
        value: f.health.costPerMau.at(-8)?.costPerMau,
      },
      {
        date: `${isoDay(shiftDay(end, -2))}T00:00:00Z`,
        value: f.health.costPerMau.at(-1)?.costPerMau,
      },
    ]);
  });

  it("prices each day with that day's FinOps book and gaps a day without one", async () => {
    const s = sources();
    const hole = isoDay(shiftDay(end, -6));
    s.finops = vi.fn(async () => ({
      mrr: Object.fromEntries(
        Object.entries(finopsMrr).filter(([day]) => day !== hole)
      ),
      paying: finopsHistory.paying,
      payingCustomers: finopsHistory.payingCustomers,
      nonUsdPaying: finopsHistory.nonUsdPaying,
      refreshed: finopsHistory.refreshed,
    }));
    const wall = await computeWall(s, now);
    const f = await all(wall, s);
    const at = (rows: Row[], day: string) =>
      rows.find((r) => String(r.date).slice(0, 10) === day);
    expect(at(f.revenue.arpmau, hole)).toBeUndefined();
    expect(at(f.health.cost, hole)?.revenuePerDay).toBeNull();
    const day = isoDay(shiftDay(end, -5));
    const book = finopsMrr[day].unlimited + finopsMrr[day].plus;
    expect(at(f.health.cost, day)?.revenuePerDay).toBeCloseTo(book / 30.4375);
    const point = at(f.revenue.arpmau, day)!;
    expect(point.finopsArpmau).toBeCloseTo(book / (point.mau as number), 1);
  });

  it("bridges a failed-run book day with the prior book, marked, and keeps the stat on a real snapshot", async () => {
    const s = sources();
    const hole = isoDay(shiftDay(end, -6));
    const before = isoDay(shiftDay(end, -7));
    const yesterday = isoDay(shiftDay(end, -1));
    const today = isoDay(end);
    s.finops = vi.fn(async () =>
      carryBookGaps({
        ...finopsHistory,
        // A failed run yesterday and a book already written today: yesterday is
        // carried, so the stat must fall back to the real snapshot before it.
        mrr: {
          ...Object.fromEntries(
            Object.entries(finopsMrr).filter(
              ([day]) => day !== hole && day !== yesterday
            )
          ),
          [today]: finopsMrr[yesterday],
        },
      })
    );
    const wall = await computeWall(s, now);
    const f = await all(wall, s);
    const at = (rows: Row[], day: string) =>
      rows.find((r) => String(r.date).slice(0, 10) === day);
    expect(at(f.revenue.mrr, hole)).toMatchObject({
      unlimited: finopsMrr[before].unlimited,
      carriedFrom: Date.parse(`${before}T00:00:00Z`),
    });
    expect(at(f.revenue.mrr, before)?.carriedFrom).toBeUndefined();
    expect(at(f.health.cost, hole)?.revenuePerDay).toBeCloseTo(
      (finopsMrr[before].unlimited + finopsMrr[before].plus) / 30.4375
    );
    const twoBack = isoDay(shiftDay(end, -2));
    // Same dollars as the carried day, but dated and labelled as the real book.
    expect(value(wall, "revenue.mrr").value).toBe(
      finopsMrr[twoBack].unlimited + finopsMrr[twoBack].plus
    );
    expect(value(wall, "revenue.mrr").dataThrough).toBe(`${twoBack}T00:00:00Z`);
  });

  it("shades the maturing span from each cohort line's last point to now", async () => {
    const s = sources();
    const wall = await computeWall(s, now);
    const f = await all(wall, s);
    // Cohorts roll daily: week one ends 8 days back, retained 38 days back.
    expect(f.activation.maturing).toEqual([
      { date: `${isoDay(shiftDay(end, -8))}T00:00:00Z`, maturing: 1 },
      { date: now.toISOString(), maturing: 1 },
    ]);
    expect(f.activation.activation.at(-1)?.date).toBe(
      f.activation.maturing[0].date
    );
    expect(f.activation.capture.at(-1)?.date).toBe(
      f.activation.maturing[0].date
    );
    expect(f.retention.retainedMaturing[0].date).toBe(
      `${isoDay(shiftDay(end, -38))}T00:00:00Z`
    );
    expect(f.retention.retained.at(-1)?.date).toBe(
      f.retention.retainedMaturing[0].date
    );
  });

  it("never anchors to fixture money and uses same-source FinOps change for the MRR delta", async () => {
    const s = sources();
    const wall = await computeWall(s, now);
    for (const m of wall.metrics) if (m.id === "revenue.mrr") m.fixture = true;
    const frames = assembleSeries(
      "headline",
      { finops: await s.finops("") },
      wall,
      now
    );
    const latest = finopsMrr[isoDay(shiftDay(end, -1))];
    expect(frames.mrr.at(-1)?.value).toBe(latest.unlimited + latest.plus);
    const weekAgo = finopsMrr[isoDay(shiftDay(end, -8))];
    expect(frames.mrr[0].value).toBe(weekAgo.unlimited + weekAgo.plus);
  });
});

describe("margin by plan (allocated estimate)", () => {
  const day = (k: number) => isoDay(shiftDay(end, -k));
  const plans = (scale: number) => ({
    unlimited: { usd: 40 * scale, users: 4, varUsd: 0, varUsers: 0 },
    unlimited_v2: { usd: 30 * scale, users: 3, varUsd: 0, varUsers: 0 },
    operator: { usd: 10 * scale, users: 1, varUsd: 0, varUsers: 0 },
    plus: { usd: 5 * scale, users: 1, varUsd: 0, varUsers: 0 },
    architect: { usd: 2 * scale, users: 1, varUsd: 0, varUsers: 0 },
    basic: { usd: 60 * scale, users: 8, varUsd: 0, varUsers: 0 },
    unattributed: { usd: 0.5, users: 1, varUsd: 0, varUsers: 0 },
    none: { usd: 0.25, users: 1, varUsd: 0, varUsers: 0 },
  });
  const book = {
    unlimited: 3_000,
    unlimited_v2: 2_000,
    operator: 900,
    plus: 300,
    architect: 200,
  };
  const legs = async (
    sttMeasured: Record<string, Record<string, number>> = {},
    saasMeasured: Record<string, number> = {},
    saasAnnualPartial: Record<string, string> = {}
  ) => ({
    billing: await billing(),
    // FinOps cost settles ~D−3: days 6..3, with day 5 missing.
    planCost: {
      plans: { [day(6)]: plans(1), [day(4)]: plans(1.1), [day(3)]: plans(1) },
      sttMeasured,
      saasMeasured,
      saasAnnualPartial,
      sttCash: {},
    },
    // The book is missing day 4 (like 2026-09-29) and has today's snapshot.
    finops: {
      mrr: Object.fromEntries([7, 6, 5, 3, 2, 1, 0].map((k) => [day(k), book])),
      paying: {},
      payingCustomers: {},
      nonUsdPaying: {},
      refreshed: {},
    },
  });

  it("draws only days with both cost and revenue and reconciles to the all-in total", async () => {
    const f = assembleSeries("health", await legs(), null, now);
    const rows = f.marginByPlan;
    // Day 5 has no cost, day 4 no revenue: gaps, never zero; ends at day 3.
    expect(rows.map((r) => String(r.date).slice(0, 10))).toEqual([
      day(6),
      day(3),
    ]);
    const allIn = new Map(f.cost.map((r) => [String(r.date).slice(0, 10), r]));
    for (const r of rows) {
      const date = String(r.date).slice(0, 10);
      expect(r.allInTotal).toBeCloseTo(allIn.get(date)!.total as number, 1);
      const parts =
        MARGIN_PLANS.reduce((s, p) => s + (r[`${p}Cost`] as number), 0) +
        (r.unattributedCost as number);
      expect(parts).toBeCloseTo(r.allInTotal as number, 1);
      expect(r.shared).toBeCloseTo(
        (r.allInTotal as number) - (r.finopsTotal as number),
        1
      );
    }
    const r = rows.at(-1)!;
    // The shared remainder is spread by cost-active user-days (Neo: 4 of 20).
    expect(r.unlimitedCost).toBeCloseTo(
      40 + ((r.shared as number) * 4) / 20,
      1
    );
    const revenue = 3_000 / (365.25 / 12);
    expect(r.unlimitedRevenue).toBeCloseTo(revenue, 2);
    expect(r.unlimitedPct).toBeCloseTo(
      (100 * (revenue - (r.unlimitedCost as number))) / revenue,
      0
    );
    // Free: no revenue, so no margin %; its margin is −cost in $/day.
    expect(r.basicPct).toBeNull();
    expect(r.basicMargin).toBeCloseTo(-(r.basicCost as number), 2);
    expect(r.basicMargin as number).toBeLessThan(0);
    // `unattributed` and other FinOps segments stay their own row.
    expect(r.unattributedCost).toBeCloseTo(
      0.75 + ((r.shared as number) * 2) / 20,
      1
    );
    expect(f.marginStatus[0].text).toBe(
      `Margin through ${new Date(`${day(3)}T00:00:00Z`).toLocaleDateString(
        "en-US",
        { month: "short", day: "numeric", timeZone: "UTC" }
      )} · STT estimate · SaaS estimate · Infra non-GCP estimate as of Oct 16 · Stripe fees unavailable (finops key scope)`
    );
  });

  it("never emits a day older than the panel's 35-day window", () => {
    // Prod 2026-11-10: the only day with both plan cost and a book was 35 days
    // back, at 00:00Z — before the panel's now − 35d start, so Grafana showed
    // "Data outside time range" instead of the empty-state message.
    const at = (k: number) => ({ [day(k)]: plans(1) });
    const legs = {
      planCost: { plans: { ...at(MARGIN_DAYS), ...at(MARGIN_DAYS - 1) } },
      finops: {
        mrr: { [day(MARGIN_DAYS)]: book, [day(MARGIN_DAYS - 1)]: book },
      },
    } as unknown as Parameters<typeof marginFrames>[0];
    const allIn = [MARGIN_DAYS, MARGIN_DAYS - 1].map((k) => ({
      date: day(k),
      total: 500,
    })) as unknown as Parameters<typeof marginFrames>[1];
    const start = now.getTime() - MARGIN_DAYS * 86_400_000;
    const rows = marginFrames(legs, allIn, now);
    expect(rows.map((r) => String(r.date).slice(0, 10))).toEqual([
      day(MARGIN_DAYS - 1),
    ]);
    for (const r of rows)
      expect(Date.parse(String(r.date))).toBeGreaterThanOrEqual(start);
    // Only the out-of-window day has both inputs: an empty frame, not a hidden row.
    delete (legs.finops!.mrr as Record<string, unknown>)[day(MARGIN_DAYS - 1)];
    expect(marginFrames(legs, allIn, now)).toEqual([]);
  });

  it("prefers a measured FinOps STT line and labels it measured", async () => {
    const estimate = assembleSeries("health", await legs(), null, now);
    const f = assembleSeries(
      "health",
      await legs({ [day(3)]: { soniox: 99 } }),
      null,
      now
    );
    const at = (rows: Row[]) =>
      rows.find((r) => String(r.date).startsWith(day(3)))!;
    expect(at(f.cost)).toMatchObject({ stt: 99, sttSource: "measured" });
    expect(at(estimate.cost).sttSource).toBe("estimate");
    expect(
      (at(f.cost).total as number) - (at(estimate.cost).total as number)
    ).toBeCloseTo(99 - (at(estimate.cost).stt as number), 6);
    expect(at(f.marginByPlan).allInTotal).toBeCloseTo(
      at(f.cost).total as number,
      1
    );
    expect(f.marginStatus[0].text).toMatch(
      /· STT measured · SaaS estimate · Infra non-GCP estimate as of Oct 16 · Stripe fees unavailable \(finops key scope\)$/
    );
  });

  it("uses measured Mercury SaaS, labels its source, and yields the total", async () => {
    const estimate = assembleSeries("health", await legs(), null, now);
    const f = assembleSeries(
      "health",
      await legs({}, { [day(3)]: 0 }),
      null,
      now
    );
    const at = (rows: Row[]) =>
      rows.find((r) => String(r.date).startsWith(day(3)))!;
    expect(at(f.cost)).toMatchObject({
      saas: 0,
      saasSource: "measured",
      saasMeasuredUsd: 0,
      saasEstimateUsd: null,
    });
    expect(at(estimate.cost)).toMatchObject({
      saasSource: "estimate",
      saasMeasuredUsd: null,
    });
    expect(
      (at(f.cost).total as number) - (at(estimate.cost).total as number)
    ).toBeCloseTo(-(at(estimate.cost).saas as number), 6);
    expect(f.marginStatus[0].text).toMatch(
      /· STT estimate · measured SaaS \(Mercury\) · Infra non-GCP estimate as of Oct 16 · Stripe fees unavailable \(finops key scope\)$/
    );
  });

  it("uses the measured Mercury infra run rate and owns the total once measured", async () => {
    const estimate = assembleSeries("health", await legs(), null, now);
    const base = await legs();
    const f = assembleSeries(
      "health",
      {
        ...base,
        infra: {
          infraMeasured: { [day(3)]: 32.87 },
          infraAnnualPartial: {},
          infraStripeFeesCash: {},
        },
      },
      null,
      now
    );
    const at = (rows: Row[]) =>
      rows.find((r) => String(r.date).startsWith(day(3)))!;
    expect(at(f.cost)).toMatchObject({
      infra: 32.87,
      infraSource: "measured",
      infraMeasuredUsd: 32.87,
      infraEstimateUsd: null,
      infraFeesCashUsd: null,
    });
    expect(at(estimate.cost)).toMatchObject({
      infraSource: "estimate",
      infraMeasuredUsd: null,
    });
    expect(
      (at(f.cost).total as number) - (at(estimate.cost).total as number)
    ).toBeCloseTo(32.87 - (at(estimate.cost).infra as number), 6);
    expect(f.marginStatus[0].text).toMatch(
      /· STT estimate · SaaS estimate · measured Infra non-GCP \(Mercury\) as of Oct 16 · Stripe fees unavailable \(finops key scope\)$/
    );
  });

  it("prices a floored partial infra day by the dated constant, fee cash on its own field (Luna r2 P1/P2)", async () => {
    const base = await legs();
    const f = assembleSeries(
      "health",
      {
        ...base,
        // A partial row below the constant, with excluded fee cash while the
        // fee leg is unavailable (legs() carries no fee table).
        infra: {
          infraMeasured: { [day(3)]: 3.75 },
          infraAnnualPartial: { [day(3)]: "history_under_12_months" },
          infraStripeFeesCash: { [day(3)]: 4 },
        },
      },
      null,
      now
    );
    const row = f.cost.find((r) => String(r.date).startsWith(day(3)))!;
    const constant = INFRA_MONTHLY_USD / (365.25 / 12);
    // The constant floors the base; the series says "estimate", carries the
    // constant in the estimate field and the fee cash apart — neither series
    // absorbs the other, and they sum to the line.
    expect(row).toMatchObject({
      infraSource: "estimate",
      infraMeasuredUsd: null,
      infraFeesCashUsd: 4,
    });
    expect(row.infraEstimateUsd).toBeCloseTo(constant, 6);
    expect(row.infra).toBeCloseTo(constant + 4, 6);
    // The margin line prices Infra by the constant and states the floor; the
    // constant's own as-of (Oct 23) is later than STT/SaaS's, so Oct 16 stays.
    expect(f.marginStatus[0].text).toMatch(
      /· STT estimate · SaaS estimate · Infra non-GCP estimate \(floors partial Mercury run rate\) as of Oct 16 · Stripe fees unavailable \(finops key scope\)$/
    );
    expect(f.estimates.find((e) => e.line === "Infra")).toMatchObject({
      asOf: INFRA_AS_OF,
      stale: 0,
    });
  });

  it("counts the Mercury stripe_fees cash on every rendered frame while the fee line is dark (Luna r2 P2)", async () => {
    const base = await legs();
    // Cash on every frame the wall renders — the oldest included. The frames
    // span the 60 days ending at the D−2 cutoff (days 61..2 here); a history
    // read that stops 40 days back drops the cash from the oldest 19.
    const cash = Object.fromEntries(
      Array.from({ length: HEALTH_COST_DAYS }, (_, i) => [day(i + 2), 4])
    );
    const f = assembleSeries(
      "health",
      {
        ...base,
        infra: {
          infraMeasured: {},
          infraAnnualPartial: {},
          infraStripeFeesCash: cash,
        },
      },
      null,
      now
    );
    expect(f.cost).toHaveLength(HEALTH_COST_DAYS);
    expect(String(f.cost[0].date).slice(0, 10)).toBe(day(HEALTH_COST_DAYS + 1));
    expect(String(f.cost.at(-1)!.date).slice(0, 10)).toBe(day(2));
    // Every frame, the oldest first: the dated constant base plus the cash,
    // the fee line dark — the money sits on exactly one line on every day.
    const constant = INFRA_MONTHLY_USD / (365.25 / 12);
    for (const r of f.cost) {
      expect(r.infraFeesCashUsd).toBe(4);
      expect(r.infra).toBeCloseTo(constant + 4, 6);
      expect(r.feesUnavailable).toBe(1);
    }
  });

  it("flags the cost frames once a manual estimate is older than 35 days", async () => {
    const fresh = assembleSeries("health", await legs(), null, now);
    expect(fresh.cost.every((r) => r.estimateStale === 0)).toBe(true);
    const later = new Date("2026-12-01T12:00Z"); // past every line's threshold
    const f = assembleSeries("health", {}, null, later);
    expect(f.estimates).toEqual([
      expect.objectContaining({ line: "STT", asOf: "2026-10-16", stale: 1 }),
      expect.objectContaining({ line: "SaaS", asOf: "2026-10-16", stale: 1 }),
      expect.objectContaining({
        line: "Infra",
        asOf: INFRA_AS_OF,
        stale: 1,
      }),
    ]);
    expect(f.marginStatus[0].text).toBe(
      "Margin through — · STT estimate · SaaS estimate · Infra non-GCP estimate as of Oct 16 (stale) · Stripe fees unavailable (finops key scope)"
    );
  });

  it("keeps modelled Modulate and cash out of the STT measured series (Luna P2)", async () => {
    const base = await legs({ [day(3)]: { soniox: 99, deepgram: 11 } });
    const f = assembleSeries(
      "health",
      {
        ...base,
        planCost: {
          ...base.planCost,
          sttCash: { [day(3)]: { deepgram: 5, modulate: 20 } },
        },
        modulate: {
          byDay: {
            [day(3)]: {
              usd: 20.5,
              seconds: 1_230_000,
              pricePerHour: 0.06,
              priceAsOf: "2026-10-18",
            },
          },
          price: 0.06,
          priceAsOf: "2026-10-18",
        },
      },
      null,
      now
    );
    const at = f.cost.find((r) => String(r.date).startsWith(day(3)))!;
    // Measured = Soniox usage + measured Deepgram ONLY; the modelled Modulate
    // dollars have their own series and never enter "STT measured".
    expect(at.stt).toBeCloseTo(99 + 11 + 20.5);
    expect(at.sttMeasuredUsd).toBeCloseTo(110);
    expect(at.sttModulateModelledUsd).toBeCloseTo(20.5);
    expect(at.sttEstimateUsd).toBeNull();
    expect(at.sttCashUsd).toBeNull(); // measured Deepgram wins over its cash; modelled wins over Modulate cash
    expect(
      (at.sttMeasuredUsd as number) + (at.sttModulateModelledUsd as number)
    ).toBeCloseTo(at.stt as number);
  });

  it("reads plan cost and both vendor STT legs as health legs", async () => {
    const s = sources();
    const vendorBalance = vi.fn(async () => ({
      snapshots: 0,
      latestTs: null,
      asOf: null,
      spend: {},
      flags: {},
    }));
    const modulate = vi.fn(async () => ({
      byDay: {},
      price: null,
      priceAsOf: null,
    }));
    await seriesPayload("health", Promise.resolve(null), now, {
      ...s,
      vendorBalance,
      modulate,
    });
    expect(s.planCost).toHaveBeenCalledWith(isoDay(now));
    expect(vendorBalance).toHaveBeenCalledWith(isoDay(now));
    expect(modulate).toHaveBeenCalledWith(isoDay(now));
  });

  it("reads plan cost as a health leg", async () => {
    const s = sources();
    await seriesPayload("health", Promise.resolve(null), now, s);
    expect(s.planCost).toHaveBeenCalledWith(isoDay(now));
  });
});

describe("v3 series cold-load and cache rules", () => {
  it("returns honest loading frames within five seconds while one shared refresh continues", async () => {
    vi.useFakeTimers();
    const s = sources();
    s.query = vi.fn(() => new Promise<never>(() => {}));
    const retain = vi.fn();
    const pending = Promise.all([
      seriesPayload("growth", Promise.resolve(null), now, s, retain),
      seriesPayload("growth", Promise.resolve(null), now, s, retain),
    ]);
    await vi.advanceTimersByTimeAsync(5_000);
    const [a, b] = await pending;
    expect(a).toMatchObject({ refreshing: true, partial: true });
    expect(a.frames.weekly).toEqual([]);
    expect(b.gaps.growth).toBe("Series refresh running");
    expect(retain).toHaveBeenCalledTimes(1);
    expect(s.query).toHaveBeenCalledTimes(1); // single flight, serial lane
  });

  it("memoizes series reads for the UTC day and serves last-good legs after a failed next-day refresh", async () => {
    const s = sources();
    await seriesPayload("growth", Promise.resolve(null), now, s);
    const calls = (s.query as ReturnType<typeof vi.fn>).mock.calls.length;
    await seriesPayload("growth", Promise.resolve(null), now, s);
    expect((s.query as ReturnType<typeof vi.fn>).mock.calls.length).toBe(calls);
    const tomorrow = new Date(now.getTime() + 13 * 3_600_000); // next UTC day, <24h old
    s.query = vi.fn(async () => {
      throw new Error("PostHog down");
    });
    const next = await seriesPayload(
      "growth",
      Promise.resolve(null),
      tomorrow,
      s
    );
    expect(next.frames.weekly).toHaveLength(VISIBLE_WEEKS);
    expect(next.cacheStale).toBe(true);
    expect(next.gaps.growth).toContain("PostHog");
  });

  it("serves partial history and retries only the missing periods", async () => {
    const s = sources();
    let reads = 0;
    s.query = vi.fn(async (sql: string) => {
      // Fail three non-adjacent periods (0, 2, 4) on the first sweep only.
      if (sql.includes("__churned") && [0, 2, 4].includes(reads++))
        throw new Error("504");
      return query(sql);
    });
    const first = await seriesPayload("growth", Promise.resolve(null), now, s);
    expect(first.frames.weekly).toHaveLength(VISIBLE_WEEKS - 3);
    expect(first.partial).toBe(true);
    const later = new Date(now.getTime() + 3 * 60_000);
    const before = (s.query as ReturnType<typeof vi.fn>).mock.calls.length;
    const second = await seriesPayload(
      "growth",
      Promise.resolve(null),
      later,
      s
    );
    expect(
      (s.query as ReturnType<typeof vi.fn>).mock.calls.length - before
    ).toBe(3);
    expect(second.frames.weekly).toHaveLength(VISIBLE_WEEKS);
  });

  it("stops a saturated sweep after two failures and backs off exponentially", async () => {
    const s = sources();
    s.query = vi.fn(async () => {
      throw new Error("PostHog 504");
    });
    const at = (ms: number) => new Date(now.getTime() + ms);
    await seriesPayload("growth", Promise.resolve(null), now, s);
    expect(s.query).toHaveBeenCalledTimes(2);
    await seriesPayload("growth", Promise.resolve(null), at(59_000), s);
    expect(s.query).toHaveBeenCalledTimes(2); // 60s cooldown
    await seriesPayload("growth", Promise.resolve(null), at(61_000), s);
    expect(s.query).toHaveBeenCalledTimes(4);
    await seriesPayload(
      "growth",
      Promise.resolve(null),
      at(61_000 + 119_000),
      s
    );
    expect(s.query).toHaveBeenCalledTimes(4); // doubled to 120s
    await seriesPayload(
      "growth",
      Promise.resolve(null),
      at(61_000 + 121_000),
      s
    );
    expect(s.query).toHaveBeenCalledTimes(6);
  });
});

describe("the warm scheduler fills legs off the viewing path", () => {
  it("runs every leg to completion so the first viewer reads complete legs", async () => {
    const store = memorySeriesStore();
    const w = { ...sources(), store, instance: "warm" };
    const legs = await warmSeries(now, w);
    // Every usage leg completed; legs whose sources this fixture omits report why.
    for (const leg of ["growth", "curve", "retainedHistory", "captureSource"])
      expect(legs[leg]).toMatchObject({ complete: true, reason: null });
    resetSeriesCache(); // a viewer on another instance, same shared store
    const v = { ...sources(), store, instance: "viewer" };
    const growth = await seriesPayload("growth", Promise.resolve(null), now, v);
    const retention = await seriesPayload(
      "retention",
      Promise.resolve(null),
      now,
      v
    );
    expect(v.query).not.toHaveBeenCalled();
    expect(growth).toMatchObject({ refreshing: false, partial: false });
    expect(retention.refreshing).toBe(false);
  });

  it("is a store read only once the day is complete", async () => {
    const store = memorySeriesStore();
    const w = { ...sources(), store, instance: "warm" };
    await warmSeries(now, w);
    const reads = (w.query as ReturnType<typeof vi.fn>).mock.calls.length;
    await warmSeries(new Date(now.getTime() + 10 * 60_000), w);
    expect((w.query as ReturnType<typeof vi.fn>).mock.calls.length).toBe(reads);
  });

  it("refills a leg the same day when its row version changes", async () => {
    const store = memorySeriesStore();
    const w = { ...sources(), store, instance: "warm" };
    await warmSeries(now, w);
    type Stored = { entry: { at: number; version?: number } };
    const doc = (leg: string) =>
      store.docs.get(`wall-series:v1:leg:${leg}`) as Stored;
    expect(doc("growth").entry.version).toBe(2);
    // Rows written before the growth bump carry no version.
    delete doc("growth").entry.version;
    const curveAt = doc("curve").entry.at;
    resetSeriesCache();
    const later = new Date(now.getTime() + 10 * 60_000);
    await warmSeries(later, w);
    expect(doc("growth").entry).toMatchObject({
      version: 2,
      at: later.getTime(),
    });
    expect(doc("curve").entry.at).toBe(curveAt);
  });

  it("answers within its budget while unfinished fills keep running", async () => {
    vi.useFakeTimers();
    const w = { ...sources(), store: memorySeriesStore(), instance: "warm" };
    w.query = vi.fn(() => new Promise<never>(() => {}));
    const retain = vi.fn();
    const pending = warmSeries(now, w, 1_000, retain);
    await vi.advanceTimersByTimeAsync(1_000);
    const legs = await pending;
    expect(legs.growth).toMatchObject({ complete: false });
    expect(retain).toHaveBeenCalled(); // the fill outlives the request
  });

  it("never serves a leg value older than 24 hours", async () => {
    const store = memorySeriesStore();
    const s = { ...sources(), store };
    await seriesPayload("growth", Promise.resolve(null), now, s);
    // The next day's refresh is still running when the board reads the leg.
    vi.useFakeTimers();
    s.query = vi.fn(() => new Promise<never>(() => {}));
    const later = new Date(now.getTime() + 24 * 3_600_000 + 60_000);
    resetSeriesCache();
    const pending = seriesPayload("growth", Promise.resolve(null), later, s);
    await vi.advanceTimersByTimeAsync(5_000);
    const served = await pending;
    expect(served.frames.weekly).toEqual([]);
    expect(served.gaps.growth).toBe("Series data older than 24h");
    expect(served.staleUntil).toBeNull(); // nothing served, nothing to bound
  });

  it("bounds a retained snapshot metric by when it was retained", async () => {
    const s = { ...sources(), store: memorySeriesStore() };
    const wall = await computeWall(s, now);
    const retained = new Date(now.getTime() - 20 * 3_600_000).toISOString();
    const kept = {
      ...wall,
      metrics: wall.metrics.map((m, i) =>
        i === 0 ? { ...m, value: m.value ?? 1, retainedSince: retained } : m
      ),
    };
    const served = await seriesPayload(
      "headline",
      Promise.resolve(kept),
      now,
      s
    );
    expect(Date.parse(served.staleUntil!)).toBe(
      Date.parse(retained) + 24 * 3_600_000
    );
  });

  it("drops a retained snapshot metric 24h after it was retained", async () => {
    const s = { ...sources(), store: memorySeriesStore() };
    const wall = await computeWall(s, now);
    const retained = new Date(now.getTime() - 25 * 3_600_000).toISOString();
    const kept = {
      ...wall,
      metrics: wall.metrics.map((m, i) =>
        i === 0 ? { ...m, value: m.value ?? 1, retainedSince: retained } : m
      ),
    };
    const served = await seriesPayload(
      "headline",
      Promise.resolve(kept),
      now,
      s
    );
    // The bound now comes only from values still within 24h.
    expect(Date.parse(served.staleUntil!)).toBeGreaterThan(now.getTime());
    // Its trend points go too. Mark them with a sentinel the legs never produce.
    const SENTINEL = 987_654;
    const marked = (since?: string) => ({
      ...wall,
      metrics: wall.metrics.map((m) =>
        m.id === "growth.wau"
          ? {
              ...m,
              retainedSince: since,
              trend: m.trend.map((t) => ({ ...t, value: SENTINEL })),
            }
          : m
      ),
    });
    expect(
      wall.metrics.find((m) => m.id === "growth.wau")!.trend.length
    ).toBeGreaterThan(0);
    const within = await seriesPayload(
      "growth",
      Promise.resolve(
        marked(new Date(now.getTime() - 3_600_000).toISOString())
      ),
      now,
      s
    );
    expect(JSON.stringify(within.frames)).toContain(String(SENTINEL));
    const expired = await seriesPayload(
      "growth",
      Promise.resolve(marked(retained)),
      now,
      s
    );
    expect(JSON.stringify(expired.frames)).not.toContain(String(SENTINEL));
  });

  it("tells the proxy when its oldest served value turns 24h old", async () => {
    const s = { ...sources(), store: memorySeriesStore() };
    const served = await seriesPayload("growth", Promise.resolve(null), now, s);
    expect(Date.parse(served.staleUntil!)).toBe(now.getTime() + 24 * 3_600_000);
  });

  it("reports a failing leg's controlled reason instead of hiding it", async () => {
    const w = { ...sources(), store: memorySeriesStore(), instance: "warm" };
    w.planCost = vi.fn(async () => {
      throw new WallSourceError(
        "omi_finops.mercury_saas_daily not readable by the admin BigQuery identity (missing dataViewer grant)"
      );
    });
    const legs = await warmSeries(now, w);
    expect(legs.planCost).toMatchObject({
      complete: false,
      reason:
        "omi_finops.mercury_saas_daily not readable by the admin BigQuery identity (missing dataViewer grant)",
    });
  });
});

describe("v3 series converge across Cloud Run instances", () => {
  const settle = () => new Promise((r) => setTimeout(r, 0));

  it("lets one instance refresh a leg while others serve without reading", async () => {
    const store = memorySeriesStore();
    const a = { ...sources(), store, instance: "a" };
    a.query = vi.fn(() => new Promise<never>(() => {}));
    const first = seriesPayload("growth", Promise.resolve(null), now, a);
    await settle();
    resetSeriesCache(); // instance b: cold process, same shared store
    const b = { ...sources(), store, instance: "b" };
    const served = await seriesPayload("growth", Promise.resolve(null), now, b);
    expect(b.query).not.toHaveBeenCalled();
    expect(served).toMatchObject({ refreshing: true, partial: true });
    expect(served.gaps.growth).toBe("Series refresh running");
    void first;
  });

  it("serves the shared last-good on a cold instance with zero reads", async () => {
    const store = memorySeriesStore();
    const a = { ...sources(), store, instance: "a" };
    const filled = await seriesPayload("growth", Promise.resolve(null), now, a);
    expect(filled.partial).toBe(false);
    resetSeriesCache();
    const b = { ...sources(), store, instance: "b" };
    const served = await seriesPayload("growth", Promise.resolve(null), now, b);
    expect(b.query).not.toHaveBeenCalled();
    expect(served.frames.weekly).toEqual(filled.frames.weekly);
    expect(served).toMatchObject({ refreshing: false, partial: false });
    // Reads live inside the leg doc: bounded docs, no per-read garbage.
    expect(Array.from(store.docs.keys())).toEqual([
      "wall-series:v1:leg:growth",
    ]);
  });

  it("resumes an abandoned fill from its persisted reads after the lease lapses", async () => {
    const store = memorySeriesStore();
    const a = { ...sources(), store, instance: "a" };
    let served = 0;
    a.query = vi.fn((sql: string) =>
      served++ < 3 ? query(sql) : new Promise<never>(() => {})
    );
    void seriesPayload("growth", Promise.resolve(null), now, a);
    for (let i = 0; i < 10; i++) await settle();
    expect(a.query).toHaveBeenCalledTimes(4);
    resetSeriesCache(); // instance a died mid-fill
    const later = new Date(now.getTime() + LEASE_MS + 1);
    const b = { ...sources(), store, instance: "b" };
    const resumed = await seriesPayload(
      "growth",
      Promise.resolve(null),
      later,
      b
    );
    expect(b.query).toHaveBeenCalledTimes(GROWTH_WEEKS - 3);
    expect(resumed.frames.weekly).toHaveLength(VISIBLE_WEEKS);
  });

  it("lets a dev server serve shared legs but fill only in its own memory", async () => {
    const shared = memorySeriesStore();
    await seriesPayload("growth", Promise.resolve(null), now, {
      ...sources(),
      store: shared,
    });
    const before = JSON.stringify(Array.from(shared.docs.entries()));
    const writes = vi.spyOn(shared, "write");
    const leases = vi.spyOn(shared, "acquire");
    const dev = { ...sources(), store: readThroughStore(shared) };
    const growth = await seriesPayload(
      "growth",
      Promise.resolve(null),
      now,
      dev
    );
    expect(dev.query).not.toHaveBeenCalled(); // the shared leg is served
    expect(growth.frames.weekly).toHaveLength(VISIBLE_WEEKS);
    const revenue = await seriesPayload(
      "revenue",
      Promise.resolve(null),
      now,
      dev
    ); // a leg the shared store lacks fills locally
    expect(dev.query).toHaveBeenCalled();
    expect(revenue.gaps).toEqual({});
    expect(revenue.frames.arpmau.length).toBeGreaterThan(1);
    expect(writes).not.toHaveBeenCalled();
    expect(leases).not.toHaveBeenCalled();
    expect(JSON.stringify(Array.from(shared.docs.entries()))).toBe(before);
  });

  it("keeps the headline whole when only older MAU windows time out", async () => {
    const s = { ...sources(), store: memorySeriesStore() };
    let mauReads = 0;
    s.query = vi.fn(async (sql: string) => {
      if (sql.includes("spans") && mauReads++ > 0)
        throw new Error("PostHog execution time limit exceeded (HTTP 504)");
      return query(sql);
    });
    const head = await seriesPayload("headline", Promise.resolve(null), now, s);
    expect(head.gaps).not.toHaveProperty("mauPrior");
    const revenue = await seriesPayload(
      "revenue",
      Promise.resolve(null),
      now,
      s
    );
    expect(revenue.gaps).toHaveProperty("mauDaily");
    expect(revenue.gaps).not.toHaveProperty("mauPrior");
  });

  it("logs one aggregate line per leg attempt and a data-through status", async () => {
    const lines: Record<string, unknown>[] = [];
    const spy = vi.spyOn(console, "log").mockImplementation((line: unknown) => {
      try {
        lines.push(JSON.parse(String(line)));
      } catch {
        // not ours
      }
    });
    const s = { ...sources(), store: memorySeriesStore(), instance: "rev:abc" };
    (s.query as ReturnType<typeof vi.fn>).mockImplementationOnce(async () => {
      throw new Error("boom");
    });
    await seriesPayload("growth", Promise.resolve(null), now, s);
    const head = await seriesPayload("headline", Promise.resolve(null), now, s);
    spy.mockRestore();
    const legs = lines.filter((l) => l.event === "wall_series_leg");
    expect(legs.find((l) => l.leg === "growth")).toMatchObject({
      instance: "rev:abc",
      outcome: "partial:error",
      rows: expect.any(Number),
      duration_ms: expect.any(Number),
    });
    expect(legs.find((l) => l.leg === "billing")).toMatchObject({
      outcome: "ok",
    });
    const reads = lines.filter((l) => l.event === "wall_series_read");
    expect(reads[0]).toMatchObject({
      leg: "growth",
      outcome: "error",
      rows: 0,
    });
    for (const l of lines)
      expect(JSON.stringify(l)).not.toMatch(/SELECT|actor|distinct_id/i);
    expect(head.status?.through).toBe(isoDay(shiftDay(end, -1)));
    expect(head.frames.gaps[0]).toMatchObject({ metric: "Data through" });
    // The TV's single freshness line, without the rollup diagnostics.
    expect(String(head.frames.through[0].text)).toMatch(
      /^Data through Oct 14 \(UTC\)/
    );
    expect(String(head.frames.through[0].text)).not.toContain("rollup");
    expect(String(head.frames.gaps[0].missing)).toMatch(/^Oct 14 \(UTC\)/);
  });
});

describe("v3 series lease is fenced", () => {
  const settle = async (n = 10) => {
    for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
  };
  const read = (at: number) => ({ rows: [[at]], refreshedAt: null, at });

  it("grants exactly one of many concurrent acquires", async () => {
    const store = memorySeriesStore();
    const results = await Promise.all(
      Array.from({ length: 10 }, (_, i) =>
        store.acquire("growth", `i${i}`, now.getTime())
      )
    );
    expect(results.filter((r) => r.status === "acquired")).toHaveLength(1);
    expect(results.filter((r) => r.status === "contended")).toHaveLength(9);
  });

  it("does not fill when the lease call times out, and hands back a late grant", async () => {
    vi.useFakeTimers();
    const store = memorySeriesStore();
    let grant: (() => void) | undefined;
    const slow: SeriesStore = {
      ...store,
      acquire: (leg, holder, at) =>
        new Promise((resolve) => {
          grant = () => resolve(store.acquire(leg, holder, at));
        }),
    };
    const s = { ...sources(), store: slow, instance: "a" };
    const pending = seriesPayload("growth", Promise.resolve(null), now, s);
    await vi.advanceTimersByTimeAsync(5_000);
    const served = await pending;
    expect(s.query).not.toHaveBeenCalled();
    expect(served.gaps.growth).toBe("Shared series store unavailable");
    grant!(); // the transaction lands after we gave up on it
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(0);
    expect(store.docs.has("wall-series:v1:lease:growth")).toBe(false);
  });

  it("does not fill when the lease call errors", async () => {
    const store = memorySeriesStore();
    const s = {
      ...sources(),
      store: {
        ...store,
        acquire: async () => ({ status: "unavailable" as const }),
      },
    };
    const served = await seriesPayload("growth", Promise.resolve(null), now, s);
    expect(s.query).not.toHaveBeenCalled();
    expect(served.frames.weekly).toEqual([]);
  });

  it("rejects a stale holder's writes and stops its fill at the next read", async () => {
    const store = memorySeriesStore();
    const lines: Record<string, unknown>[] = [];
    const spy = vi.spyOn(console, "log").mockImplementation((line: unknown) => {
      try {
        lines.push(JSON.parse(String(line)));
      } catch {
        // not ours
      }
    });
    const a = { ...sources(), store, instance: "a" };
    a.query = vi.fn(async (sql: string) => {
      // Our lease lapsed and another instance took it before this read landed.
      await store.acquire("growth", "b", now.getTime() + LEASE_MS + 1);
      return query(sql);
    });
    await seriesPayload("growth", Promise.resolve(null), now, a);
    await settle();
    spy.mockRestore();
    expect(
      (a.query as ReturnType<typeof vi.fn>).mock.calls.length
    ).toBeLessThan(4);
    expect(await store.read("growth")).toBeNull(); // nothing from "a" landed
    expect(lines.find((l) => l.event === "wall_series_leg")).toMatchObject({
      leg: "growth",
      outcome: "lease_lost",
    });
    // Store level: an expired token is fenced; the live one writes.
    const late = await store.acquire("curve", "a", 0);
    const live = await store.acquire("curve", "b", LEASE_MS + 1);
    if (late.status !== "acquired" || live.status !== "acquired")
      throw new Error();
    const patch = { reads: { day: "2026-10-15", rows: { h: read(1) } } };
    expect(await store.write("curve", late.token, patch, LEASE_MS + 2)).toBe(
      "fenced"
    );
    expect(await store.write("curve", live.token, patch, LEASE_MS + 2)).toBe(
      "written"
    );
  });

  it("awaits the final write before releasing, so the next holder sees the completed doc", async () => {
    const store = memorySeriesStore();
    const order: string[] = [];
    const tracked: SeriesStore = {
      ...store,
      async write(leg, token, patch, at) {
        if (patch.entry !== undefined) {
          await new Promise((r) => setTimeout(r, 50)); // slow final commit
          order.push("final-write");
        }
        return store.write(leg, token, patch, at);
      },
      async release(leg, token) {
        order.push("release");
        return store.release(leg, token);
      },
    };
    const a = { ...sources(), store: tracked, instance: "a" };
    await seriesPayload("growth", Promise.resolve(null), now, a);
    await new Promise((r) => setTimeout(r, 100));
    expect(order).toEqual(["final-write", "release"]);
    resetSeriesCache();
    const b = { ...sources(), store, instance: "b" };
    const served = await seriesPayload("growth", Promise.resolve(null), now, b);
    expect(b.query).not.toHaveBeenCalled();
    expect(served.partial).toBe(false);
  });

  it("merges reads as a superset: a slow, older write never drops completed reads", async () => {
    const day = "2026-10-15";
    const full = {
      entry: null,
      reads: { day, rows: { h1: read(5), h2: read(6) } },
    };
    const merged = mergeLegDoc(full, { reads: { day, rows: { h1: read(1) } } });
    expect(Object.keys(merged.reads.rows).sort()).toEqual(["h1", "h2"]);
    expect(merged.reads.rows.h1.at).toBe(5); // newer kept
    expect(
      mergeLegDoc(full, { reads: { day: "2026-10-16", rows: {} } }).reads
    ).toEqual({
      day: "2026-10-16",
      rows: {},
    });
    expect(
      mergeLegDoc(full, { reads: { day: "2026-10-14", rows: { x: read(9) } } })
        .reads
    ).toBe(full.reads);
    // Through the fenced write as well.
    const store = memorySeriesStore();
    const lease = await store.acquire("growth", "a", 0);
    if (lease.status !== "acquired") throw new Error();
    await store.write("growth", lease.token, { reads: full.reads }, 1);
    await store.write(
      "growth",
      lease.token,
      { reads: { day, rows: { h1: read(1) } } },
      2
    );
    const stored = await store.read("growth");
    expect(Object.keys(stored!.reads.rows).sort()).toEqual(["h1", "h2"]);
  });

  it("fills per process, single-flight, only after the store has failed repeatedly", async () => {
    const down: SeriesStore = {
      read: async () => {
        throw new Error("unreachable");
      },
      acquire: async () => ({ status: "unavailable" }),
      renew: async () => false,
      write: async () => "unavailable",
      release: async () => {},
    };
    const s = { ...sources(), store: down };
    let t = now.getTime();
    // Each request fails twice (read + lease), so the limit is crossed on the
    // request after floor(limit / 2) failing ones.
    for (let i = 0; i < Math.floor(STORE_FAIL_LIMIT / 2); i++) {
      await seriesPayload("growth", Promise.resolve(null), new Date(t), s);
      expect(s.query).not.toHaveBeenCalled();
      t += 11_000;
    }
    await Promise.all([
      seriesPayload("growth", Promise.resolve(null), new Date(t), s),
      seriesPayload("growth", Promise.resolve(null), new Date(t), s),
    ]);
    await settle();
    expect(s.query).toHaveBeenCalledTimes(GROWTH_WEEKS); // one fill, not two
  });
});

describe("the snapshot is shared and never served cold as settled", () => {
  const today = `${isoDay(end)}T00:00:00Z`;
  const through = `${isoDay(shiftDay(end, -1))}T00:00:00Z`;
  const computeWith =
    (s: WallSources) =>
    (_sources?: WallSources, at = new Date()) =>
      computeWall(s, at);
  const series = (snapshot: Promise<WallPayload>, s: SeriesSources) =>
    Promise.all(
      (
        [
          "headline",
          "growth",
          "activation",
          "retention",
          "revenue",
          "health",
        ] as const
      ).map((name) => seriesPayload(name, snapshot, now, s))
    );
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(now);
  });

  it("serves the shared last good on a cold instance with zero PostHog reads, charts reaching the stat", async () => {
    const store = memorySeriesStore();
    const a = sources();
    const retain = vi.fn();
    await wallPayload(now, computeWith(a), retain, store);
    await Promise.all(retain.mock.calls.map(([work]) => work));
    expect(a.query).toHaveBeenCalled();
    expect(store.docs.has("wall-series:v1:leg:snapshot")).toBe(true);

    resetWallCache(); // instance b: cold process, same shared store
    resetSeriesCache();
    const b = sources();
    const compute = vi.fn(computeWith(b));
    const wall = await wallPayload(now, compute, () => {}, store);
    expect(compute).not.toHaveBeenCalled();
    expect(b.query).not.toHaveBeenCalled();
    expect(wall.refreshing).toBeFalsy();
    expect(value(wall, "growth.wau").value).not.toBeNull();

    const f = await all(wall, b);
    expect(f.activation.activation.at(-1)).toMatchObject({
      date: `${value(wall, "activation.rate").trend.at(-1)!.date}T00:00:00Z`,
      total: value(wall, "activation.rate").value,
    });
    expect(f.retention.established.at(-1)?.total).toBeCloseTo(
      value(wall, "retention.established_week").value!,
      1
    );
    expect(f.headline.activation.at(-1)?.value).toBe(
      f.activation.activation.at(-1)?.total
    );
  });

  it("serves the last good on a new instance whose first store read is slow", async () => {
    const store = memorySeriesStore();
    const retain = vi.fn();
    await wallPayload(now, computeWith(sources()), retain, store);
    await Promise.all(retain.mock.calls.map(([work]) => work));
    await all(await wallPayload(now, undefined, () => {}, store), {
      ...sources(),
      store,
    });

    resetWallCache(); // a new revision's first request: the store channel opens slowly
    resetSeriesCache();
    const slow: SeriesStore = {
      ...store,
      read: (name) =>
        new Promise((resolve) => setTimeout(resolve, 3_000)).then(() =>
          store.read(name)
        ),
    };
    const b = sources();
    const compute = vi.fn(computeWith(b));
    const pending = Promise.all([
      wallPayload(now, compute, () => {}, slow),
      seriesPayload("revenue", Promise.resolve(null), now, {
        ...b,
        store: slow,
      }),
    ]);
    await vi.advanceTimersByTimeAsync(3_000);
    const [wall, revenue] = await pending;
    expect(compute).not.toHaveBeenCalled();
    expect(wall.refreshing).toBeFalsy();
    expect(value(wall, "growth.wau").value).not.toBeNull();
    expect(b.query).not.toHaveBeenCalled();
    expect(revenue.gaps).toEqual({});
    expect(revenue.frames.mrr.length).toBeGreaterThan(0);
  });

  it("reports refreshing with no null points dated today while a cold refresh has no last good", async () => {
    const compute = vi.fn(() => new Promise<never>(() => {}));
    const snapshot = wallPayload(now, compute, () => {});
    const pending = series(snapshot, sources());
    await vi.advanceTimersByTimeAsync(5_000);
    const payloads = await pending;
    expect(compute).toHaveBeenCalledTimes(1);
    for (const p of payloads) {
      expect(p.refreshing).toBe(true);
      expect(p.gaps.snapshot).toBe("Snapshot refresh running");
      for (const rows of Object.values(p.frames))
        for (const row of rows)
          expect(row.date === today && row.value === null).toBe(false);
    }
    const head = payloads[0].frames;
    expect(head.wau).toEqual([{ date: through, value: null }]);
    expect(head.deltas.find((d) => d.key === "wau")?.text).toBe("—");
  });

  it("lets a second cold instance wait honestly on the instance holding the refresh", async () => {
    const store = memorySeriesStore();
    void wallPayload(
      now,
      vi.fn(() => new Promise<never>(() => {})),
      () => {},
      store
    );
    await vi.advanceTimersByTimeAsync(0);
    resetWallCache();
    const compute = vi.fn(computeWith(sources()));
    const wall = await wallPayload(now, compute, () => {}, store);
    expect(compute).not.toHaveBeenCalled();
    expect(wall.refreshing).toBe(true);
    expect(wall.metrics.every((m) => m.value == null)).toBe(true);
  });

  it("keeps a finished partial snapshot unsettled and marks retained headline stats stale", async () => {
    const s = { ...sources(), store: memorySeriesStore() };
    const wall = await computeWall(s, now);
    const partial: WallPayload = {
      ...wall,
      retryableFailures: 1,
      metrics: wall.metrics.map((m) =>
        m.id === "engagement.dau"
          ? { ...m, stale: true, retainedSince: now.toISOString() }
          : m
      ),
    };
    const head = await seriesPayload(
      "headline",
      Promise.resolve(partial),
      now,
      s
    );
    expect(head.refreshing).toBe(true);
    expect(String(head.frames.through[0].text)).toMatch(/ · 1 stat stale$/);
    const settled = await seriesPayload(
      "headline",
      Promise.resolve(wall),
      now,
      s
    );
    expect(settled.refreshing).toBe(false);
    expect(String(settled.frames.through[0].text)).not.toContain("stale");
  });

  it("keeps a failing source's previous metric, labelled stale, on every instance", async () => {
    const store = memorySeriesStore();
    const good = sources();
    const retain = vi.fn();
    await wallPayload(now, computeWith(good), retain, store);
    await Promise.all(retain.mock.calls.map(([work]) => work));
    const before = await wallPayload(now, computeWith(good), retain, store);

    vi.advanceTimersByTime(16 * 60_000);
    const failing = sources();
    failing.stripe = async () => {
      throw new Error("Stripe restricted read key unavailable");
    };
    failing.finops = async () => {
      throw new Error("FinOps aggregate query failed");
    };
    failing.billing = vi.fn(async () => null);
    await wallPayload(new Date(), computeWith(failing), retain, store);
    await Promise.all(retain.mock.calls.map(([work]) => work));
    resetWallCache(); // a cold instance sees the same retained metrics
    const after = await wallPayload(
      new Date(),
      computeWith(failing),
      retain,
      store
    );
    for (const id of ["revenue.mrr", "cost.net_day", "revenue.arpmau"]) {
      expect(value(after, id)).toMatchObject({
        value: value(before, id).value,
        stale: true,
        sourceFailure: expect.any(String),
      });
      expect(value(before, id).value).not.toBeNull();
    }
    expect(value(after, "growth.wau").stale).toBe(false);
  });
});

describe("variable margin frames (David 2026-10-23)", () => {
  it("bounds proxy caching to the last millisecond of meter freshness", async () => {
    const s = sources();
    const expiry = now.getTime() + 1;
    s.meter = vi.fn(async () => ({
      asOf: new Date(expiry - 3 * 3_600_000).toISOString(),
      variableMarginPct: 41.26,
      basisVersion: null,
    }));
    const fresh = await seriesPayload("health", Promise.resolve(null), now, s);
    expect(fresh.frames.variableMargin.at(-1)?.marginPct).toBe(41.3);
    expect(Date.parse(fresh.staleUntil!)).toBe(expiry);

    const expired = await seriesPayload(
      "health",
      Promise.resolve(null),
      new Date(expiry),
      s
    );
    // Current main retains the settled fallback after the meter expires.
    expect(expired.frames.variableMargin.at(-1)?.live).toBe(0);
    expect(expired.frames.variableMargin.at(-1)?.marginPct).not.toBe(41.3);
    expect(String(expired.frames.variableMarginStatus[0].text)).toContain(
      "Margin meter stale since"
    );
    expect(Date.parse(expired.staleUntil!)).toBeGreaterThan(expiry);
  });

  it("keeps a history bound earlier than meter expiry", async () => {
    const s = sources();
    s.meter = vi.fn(async () => ({
      asOf: now.toISOString(),
      variableMarginPct: 41.26,
      basisVersion: null,
    }));
    const wall = await computeWall(s, now);
    const earlier = now.getTime() + 500;
    const kept = {
      ...wall,
      metrics: wall.metrics.map((m, i) => ({
        ...m,
        value: i === 0 ? 1 : null,
        retainedSince: new Date(earlier - 24 * 3_600_000).toISOString(),
      })),
    };
    const served = await seriesPayload("health", Promise.resolve(kept), now, s);
    expect(served.frames.variableMargin.at(-1)?.marginPct).toBe(41.3);
    expect(Date.parse(served.staleUntil!)).toBe(earlier);
  });

  it.each(["empty", "rejected"])(
    "emits a standalone meter headline on cold %s billing history",
    async (history) => {
      const s = sources();
      s.billing = vi.fn(async () => {
        if (history === "rejected") throw new Error("billing unavailable");
        return { ...(await billing()), daily: [] };
      });
      const asOf = new Date(now.getTime() - 3_600_000).toISOString();
      s.meter = vi.fn(async () => ({
        asOf,
        variableMarginPct: 41.26,
        basisVersion: null,
      }));
      const served = await seriesPayload(
        "health",
        Promise.resolve(null),
        now,
        s
      );
      expect(served.frames.variableMargin).toEqual([
        {
          date: asOf,
          marginPct: 41.3,
          live: 1,
          costPerMonth: null,
          mrr: null,
          goalCost: null,
        },
      ]);
      expect(Date.parse(served.staleUntil!)).toBe(
        Date.parse(asOf) + 3 * 3_600_000
      );
      expect(s.meter).toHaveBeenCalledTimes(1);
      expect(served.frames.cost).toEqual([]);
      if (history === "rejected") expect(served.gaps.billing).toBeTruthy();
    }
  );

  it.each(["expired", "missing", "rejected"])(
    "does not fabricate a standalone headline with %s meter input",
    async (input) => {
      const s = sources();
      s.billing = vi.fn(async () => ({ ...(await billing()), daily: [] }));
      s.meter = vi.fn(async () => {
        if (input === "rejected") throw new Error("meter unavailable");
        return input === "missing"
          ? null
          : {
              asOf: new Date(now.getTime() - 3 * 3_600_000).toISOString(),
              variableMarginPct: 41.26,
              basisVersion: null,
            };
      });
      const served = await seriesPayload(
        "health",
        Promise.resolve(null),
        now,
        s
      );
      expect(served.frames.variableMargin).toEqual([]);
    }
  );

  it("trails the settled 7-day run rate against that day's book, disclosed", async () => {
    const s = sources();
    const f = await all(null, s);
    const rows = f.health.variableMargin;
    // 60 rendered days, ending at the D−2 cutoff like every cost frame.
    expect(rows).toHaveLength(60);
    const cutoff = isoDay(shiftDay(end, -2));
    const last = rows.at(-1)!;
    expect(last.date).toBe(`${cutoff}T00:00:00Z`);
    // The fixture book at the cutoff day: unlimited 500+38 plus plus 400.
    const mrr = 500 + 38 + 400;
    expect(last.mrr).toBe(mrr);
    // Cost scope/day: GCP (60 + vertexLlm avg 106) + OpenAI 10, Soniox on the
    // console constant, Modulate dark (named), fees on the dated baseline.
    // The monthly constants convert at the calendar month; the run rate then
    // scales by the contract's exact 30.44 (Luna r3 P3).
    // OpenRouter counted at its configured $23/day (David 2026-11-02).
    // Pinecone counted at its configured $80/day (David 2026-11-02).
    const perDay =
      60 +
      106 +
      10 +
      OPENROUTER_DAILY_USD +
      PINECONE_DAILY_USD +
      STT_MONTHLY_USD / (365.25 / 12) +
      STRIPE_FEES_MONTHLY_USD / (365.25 / 12);
    const cost = perDay * MARGIN_DAYS_PER_MONTH;
    expect(last.costPerMonth).toBe(Math.round(cost));
    // The fallback uses this settled day and visibly names it.
    expect(last.marginPct as number).toBeCloseTo((100 * (mrr - cost)) / mrr, 0);
    expect(f.health.variableMarginSource[0].text).toContain("Settled");
    const prev = rows.at(-2)!;
    expect(prev.marginPct as number).toBeCloseTo(
      (100 * ((prev.mrr as number) - (prev.costPerMonth as number))) /
        (prev.mrr as number),
      0
    );
    expect(last.goalCost).toBe(Math.round(mrr * (1 - VARIABLE_MARGIN_TARGET)));
    expect(last.missing).toBe("Modulate");
    // The disclosure names every line's source, including the dark ones.
    const text = f.health.variableMarginStatus[0].text as string;
    expect(text).toContain(`through ${cutoff}`);
    expect(text).toContain("MRR: FinOps plan book $938/mo");
    expect(text).toContain("0 non-USD paying subs excluded");
    expect(text).toContain("Modulate: n/a");
    expect(text).toContain("Soniox: console est.");
    expect(text).toContain("Stripe fees: est.");
    expect(text).toContain("OpenAI: invoice");
  });

  it("discloses that day's non-USD exclusion count from the FinOps book", async () => {
    const s = sources();
    s.finops = vi.fn(async () => ({
      ...finopsHistory,
      nonUsdPaying: Object.fromEntries(
        Object.keys(finopsMrr).map((day) => [day, 33])
      ),
    }));
    const f = await all(null, s);
    expect(String(f.health.variableMarginStatus[0].text)).toContain(
      "MRR: FinOps plan book $938/mo — 33 non-USD paying subs excluded"
    );
  });

  it("with no live estimate the fallback is the latest settled day and is labelled settled", async () => {
    // sources() carries no live document: the last point is settled D−2.
    const f = await all(null, sources());
    const last = f.health.variableMargin.at(-1)!;
    expect(last.live).toBe(0);
    expect(last.marginPct).not.toBeNull();
    expect(f.health.variableMarginSource[0].text).toMatch(/^Settled · /);
    expect(last.costPerMonth).not.toBeNull(); // the cost stays visible
  });

  it("headline is the margin meter's newest hourly row while it is fresh", async () => {
    const s = sources();
    const asOf = new Date(now.getTime() - 60 * 60_000).toISOString();
    s.meter = vi.fn(async () => ({
      asOf,
      variableMarginPct: 41.26,
      basisVersion: "2026-11-06.1",
    }));
    const f = await all(null, s);
    const last = f.health.variableMargin.at(-1)!;
    expect(last.marginPct).toBe(41.3);
    expect(last.live).toBe(1);
    const text = String(f.health.variableMarginStatus[0].text);
    expect(text).toContain("Headline: margin meter hour");
    expect(text).toContain("basis 2026-11-06.1");
    expect(f.health.variableMarginSource[0].text).toContain("Hourly meter");
    expect(f.health.variableMarginSource[0].text).toContain(
      asOf.slice(5, 16).replace("T", " ")
    );
  });

  it.each([0, 6])(
    "shows a fresh hourly meter with only %s daily cost rows",
    async (costDays) => {
      const s = sources();
      s.billing = vi.fn(async () => ({
        ...(await billing()),
        daily: costDays ? billingDays.slice(-costDays) : [],
      }));
      const withoutMeter = await all(null, s);
      expect(withoutMeter.health.variableMargin).toEqual([]);
      const asOf = new Date(now.getTime() - 3_600_000).toISOString();
      s.meter = vi.fn(async () => ({
        asOf,
        variableMarginPct: 12.34,
        basisVersion: null,
      }));
      const f = await all(null, s);
      expect(f.health.variableMargin).toEqual([
        expect.objectContaining({
          date: asOf,
          marginPct: 12.3,
          live: 1,
          costPerMonth: null,
          mrr: null,
          goalCost: null,
        }),
      ]);
      expect(f.health.variableMarginSource[0].text).toContain("Hourly meter");
      expect(f.health.marginLive).toEqual([]);

      s.meter = vi.fn(async () => ({
        asOf: new Date(now.getTime() - 4 * 3_600_000).toISOString(),
        variableMarginPct: 12.34,
        basisVersion: null,
      }));
      const stale = await all(null, s);
      expect(stale.health.variableMargin).toEqual([]);
      expect(stale.health.variableMarginSource[0].text).toBe(
        "No complete cost window"
      );
    }
  );

  it("a fresh meter row wins over a metered live day for the headline", async () => {
    const cutoff = isoDay(shiftDay(end, -2));
    const s = sources();
    s.billing = vi.fn(async () => ({
      ...(await billing()),
      daily: billingDays.filter((d) => d.date < cutoff),
    }));
    s.live = vi.fn(async () => ({
      runAt: now.toISOString(),
      days: {
        [cutoff]: {
          date: cutoff,
          queryEnd: `${isoDay(shiftDay(end, -1))}T00:00:00.000Z`,
          fraction: 1,
          metered: { cloudRun: 5, firestore: 0, gcs: 0, logging: 0 },
          producedAt: now.toISOString(),
        },
      },
    }));
    const withoutMeter = await all(null, s);
    expect(withoutMeter.health.variableMargin.at(-1)!.marginPct).not.toBeNull();
    s.meter = vi.fn(async () => ({
      asOf: new Date(now.getTime() - 30 * 60_000).toISOString(),
      variableMarginPct: 12.34,
      basisVersion: null,
    }));
    const f = await all(null, s);
    expect(f.health.variableMargin.at(-1)!.marginPct).toBe(12.3);
    expect(f.health.variableMargin.at(-1)!.live).toBe(1);
  });

  it("a meter row exactly three hours old is stale (the cutoff is under three hours)", async () => {
    const s = sources();
    s.meter = vi.fn(async () => ({
      asOf: new Date(now.getTime() - 3 * 3_600_000).toISOString(),
      variableMarginPct: 40,
      basisVersion: null,
    }));
    const f = await all(null, s);
    expect(f.health.variableMargin.at(-1)!.marginPct).not.toBeNull();
    expect(f.health.variableMarginSource[0].text).toMatch(
      /^Settled · .*meter stale$/
    );
    expect(String(f.health.variableMarginStatus[0].text)).toContain(
      "Margin meter stale since"
    );
  });

  it("a rejected meter read leaves the health series intact with no meter headline", async () => {
    const s = sources();
    s.meter = vi.fn(async () => {
      throw new Error("bigquery unavailable");
    });
    const f = await all(null, s);
    expect(f.health.variableMargin.length).toBeGreaterThan(0);
    expect(f.health.variableMargin.at(-1)!.marginPct).not.toBeNull();
    expect(f.health.variableMarginSource[0].text).toMatch(/^Settled · /);
    expect(String(f.health.variableMarginStatus[0].text)).toContain(
      "Margin meter row unavailable"
    );
  });

  it("a stale meter value is replaced by an explicitly dated settled margin", async () => {
    const s = sources();
    const asOf = new Date(now.getTime() - 4 * 3_600_000).toISOString();
    s.meter = vi.fn(async () => ({
      asOf,
      variableMarginPct: 41.26,
      basisVersion: null,
    }));
    const f = await all(null, s);
    const last = f.health.variableMargin.at(-1)!;
    expect(last.marginPct).not.toBe(41.3);
    expect(last.marginPct).not.toBeNull();
    expect(f.health.variableMarginSource[0].text).toMatch(
      /^Settled · .*meter stale$/
    );
    expect(last.live).toBe(0);
    expect(String(f.health.variableMarginStatus[0].text)).toContain(
      `Margin meter stale since ${asOf.slice(0, 16).replace("T", " ")}Z`
    );
  });

  it("no meter row is disclosed as unavailable, with a labelled settled fallback", async () => {
    const s = sources();
    s.meter = vi.fn(async () => null);
    const f = await all(null, s);
    expect(f.health.variableMargin.at(-1)!.marginPct).not.toBeNull();
    expect(f.health.variableMarginSource[0].text).toMatch(/^Settled · /);
    expect(String(f.health.variableMarginStatus[0].text)).toContain(
      "Margin meter row unavailable"
    );
  });

  it("parses the meter row and rejects a malformed one", () => {
    expect(
      parseMeterTile([
        {
          as_of: "2026-11-12T08:00:00Z",
          variable_margin_pct: 37.5,
          basis_version: "2026-11-06.1",
        },
      ])
    ).toEqual({
      asOf: "2026-11-12T08:00:00Z",
      variableMarginPct: 37.5,
      basisVersion: "2026-11-06.1",
    });
    expect(parseMeterTile([])).toBeNull();
    expect(
      parseMeterTile([{ as_of: "not a time", variable_margin_pct: 1 }])
    ).toBeNull();
    expect(
      parseMeterTile([
        { as_of: "2026-11-12T08:00:00Z", variable_margin_pct: null },
      ])
    ).toBeNull();
  });

  it("labels a metered D−2 as live when billing has only reached D−3", async () => {
    const cutoff = isoDay(shiftDay(end, -2));
    const s = sources();
    s.billing = vi.fn(async () => ({
      ...(await billing()),
      daily: billingDays.filter((d) => d.date < cutoff),
    }));
    s.live = vi.fn(async () => ({
      runAt: now.toISOString(),
      days: {
        [cutoff]: {
          date: cutoff,
          queryEnd: `${isoDay(shiftDay(end, -1))}T00:00:00.000Z`,
          fraction: 1,
          metered: { cloudRun: 5, firestore: 0, gcs: 0, logging: 0 },
          producedAt: now.toISOString(),
        },
      },
    }));
    const f = await all(null, s);
    const last = f.health.variableMargin.at(-1)!;
    expect(last.date).toBe(`${cutoff}T00:00:00Z`);
    expect(last.live).toBe(1);
    expect(last.marginPct).not.toBeNull();
    expect(String(f.health.variableMarginStatus[0].text)).not.toContain(
      "no fresh metered day"
    );
  });

  it.each([null, 4, 1])(
    "does not borrow a book for a live day (meter age: %s hours)",
    async (meterAgeHours) => {
      const cutoff = isoDay(shiftDay(end, -2));
      const s = sources();
      s.billing = vi.fn(async () => ({
        ...(await billing()),
        daily: billingDays.filter((d) => d.date < cutoff),
      }));
      s.live = vi.fn(async () => ({
        runAt: now.toISOString(),
        days: {
          [cutoff]: {
            date: cutoff,
            queryEnd: `${isoDay(shiftDay(end, -1))}T00:00:00.000Z`,
            fraction: 1,
            metered: { cloudRun: 5, firestore: 0, gcs: 0, logging: 0 },
            producedAt: now.toISOString(),
          },
        },
      }));
      const mrr = { ...finopsHistory.mrr };
      delete mrr[cutoff];
      s.finops = vi.fn(async () => ({ ...finopsHistory, mrr }));
      s.meter = vi.fn(async () =>
        meterAgeHours == null
          ? null
          : {
              asOf: new Date(
                now.getTime() - meterAgeHours * 3_600_000
              ).toISOString(),
              variableMarginPct: 12.34,
              basisVersion: null,
            }
      );

      const f = await all(null, s);
      const live = f.health.marginLive.at(-1)!;
      expect(live.date).toBe(`${cutoff}T00:00:00Z`);
      expect(live.live).toBe(1);
      expect(live.mrr).toBeNull();
      expect(live.marginPct).toBeNull();
      expect(live.costPerMonth).not.toBeNull();
      expect(f.health.variableMargin.at(-1)!.marginPct).toBe(
        meterAgeHours === 1 ? 12.3 : null
      );
      expect(f.health.variableMarginSource[0].text).toMatch(
        meterAgeHours === 1 ? /^Hourly meter · / : /^No MRR book · /
      );
    }
  );

  it("says the MRR is missing instead of borrowing the neighbour day's book", async () => {
    const s = sources();
    const cutoff = isoDay(shiftDay(end, -2));
    const mrr = { ...finopsHistory.mrr };
    delete mrr[cutoff];
    s.finops = vi.fn(async () => ({ ...finopsHistory, mrr }));
    const f = await all(null, s);
    const rows = f.health.variableMargin;
    const last = rows.at(-1)!;
    expect(last.date).toBe(`${cutoff}T00:00:00Z`);
    expect(last.mrr).toBeNull();
    expect(last.marginPct).toBeNull(); // the headline then shows no value
    expect(f.health.variableMarginSource[0].text).toMatch(/^No MRR book · /);
    expect(rows.at(-2)!.marginPct).not.toBeNull(); // yesterday's stands
    expect(String(f.health.variableMarginStatus[0].text)).toContain(
      "MRR: n/a (no book snapshot that day)"
    );
  });
});

describe("funnelFrames", () => {
  const now = new Date("2026-11-02T12:00:00Z");
  // period, entry, device, people, onboarded, conv1, conv7, activated, kept
  const deviceFunnel = Object.assign(
    [
      [0, "ios", 1, 40, 36, 20, 30, 28, 0],
      [0, "ios", 0, 60, 54, 6, 12, 12, 0],
      [0, "android", 0, 100, 80, 10, 20, 25, 0],
      [4, "ios", 1, 10, 9, 5, 7, 7, 5],
      [4, "ios", 0, 90, 80, 9, 18, 20, 3],
    ],
    { sourceRefreshedAt: null }
  );

  it("splits the latest cohort by paired and shows Kept from the older one", () => {
    const { funnel, wallFunnel } = funnelFrames({ deviceFunnel }, now);
    expect(funnel[0]).toEqual({
      step: "New users",
      Device: 20,
      Organic: 80,
    });
    expect(funnel.find((r) => r.step === "Activated")).toEqual({
      step: "Activated",
      Device: 70,
      Organic: 23.1,
    });
    expect(funnel.at(-1)).toEqual({
      step: "Kept, weeks 2–5",
      Device: 50,
      Organic: 3.3,
    });
    // Wall funnel drops the synthetic New users split row and uses concise <=10-char step labels.
    expect(wallFunnel.map((r) => r.step)).toEqual([
      "Onboarded",
      "D1 capture",
      "W1 capture",
      "Activated",
      "Kept W2–5",
    ]);
    expect(wallFunnel.every((r) => String(r.step).length <= 10)).toBe(true);
    expect(wallFunnel[3]).toEqual({
      step: "Activated",
      Device: 70,
      Organic: 23.1,
    });
    expect(wallFunnel[4]).toEqual({
      step: "Kept W2–5",
      Device: 50,
      Organic: 3.3,
    });
  });

  it("counts Onboarded only on clients that report it", () => {
    const rows = Object.assign(
      [
        [0, "ios", 0, 10, 5, 0, 0, 0, 0],
        [0, "windows", 0, 10, 0, 0, 0, 0, 0],
      ],
      { sourceRefreshedAt: null }
    );
    const { funnel } = funnelFrames({ deviceFunnel: rows }, now);
    expect(funnel[1]).toEqual({
      step: "Onboarded",
      Device: null,
      Organic: 50,
    });
  });

  it("orders platforms by size and leaves an absent split empty", () => {
    const { funnelPlatforms } = funnelFrames({ deviceFunnel }, now);
    expect(funnelPlatforms).toEqual([
      { platform: "iOS · 100", Device: 70, Organic: 20 },
      { platform: "Android · 100", Device: null, Organic: 25 },
    ]);
  });

  it("dates weeks by the cohort's last day, oldest first, skipping missing ones", () => {
    const { funnelWeekly } = funnelFrames({ deviceFunnel }, now);
    expect(funnelWeekly.map((r) => r.date)).toEqual([
      "2026-09-27T00:00:00Z",
      "2026-10-25T00:00:00Z",
    ]);
  });

  it("is empty when the leg has not filled", () => {
    expect(funnelFrames({}, now)).toEqual({
      funnel: [],
      wallFunnel: [],
      funnelPlatforms: [],
      funnelWeekly: [],
    });
  });
});

it("publishes weighted weekly totals but withholds sampling-sensitive growth details", () => {
  const result = growthFrames(
    {
      growth: [
        [0, "ios", 51, 6, 1, 1],
        [0, "__churned", 5],
        [0, "__days_3", 2],
        [1, "ios", 7, 12, 2, 3],
        [1, "__churned", 2],
        [1, "__days_3", 4],
      ],
    },
    null,
    new Date("2026-11-25T12:00Z")
  );
  expect(result.weekly.at(-1)).toMatchObject({
    total: 51,
    new: null,
    retained: null,
    churned: null,
    resurrected: null,
    quickRatio: null,
    stickiness: null,
  });
  expect(result.weekly.at(-2)).toMatchObject({
    total: 7,
    new: 3,
    retained: 2,
    churned: -2,
  });
  expect(result.power).toEqual([]);
});

it("compares Power users on foreground and MCP days across the sampling cutover", () => {
  const result = growthFrames(
    {
      growth: [
        [0, "ios", 51, 6, 1, 1],
        [0, "__days_1", 40],
        [0, "__fgdays_1", 3],
        [0, "__fgdays_2", 1],
        [4, "ios", 30, 6, 1, 1],
        [4, "__days_1", 25],
        [4, "__fgdays_1", 1],
        [4, "__fgdays_7", 1],
      ],
    },
    null,
    new Date("2026-12-04T12:00Z")
  );
  expect(result.power).toHaveLength(7);
  expect(result.power[0]).toEqual({
    days: "1d",
    "This week": 75,
    "4 weeks earlier": 50,
  });
  expect(result.power[1]).toMatchObject({
    "This week": 25,
    "4 weeks earlier": null,
  });
  expect(result.power[6]).toMatchObject({ "4 weeks earlier": 50 });
});

it("clamps sampled capture steps in funnelFrames to 100%", () => {
  const rows = Object.assign(
    [
      [0, "macos", 1, 20, 18, 50, 50, 12, 0],
      [0, "macos", 0, 80, 60, 10, 20, 10, 0],
    ],
    { sourceRefreshedAt: null }
  );
  const { funnel } = funnelFrames(
    { deviceFunnel: rows },
    new Date("2026-12-04T12:00Z")
  );
  expect(funnel.find((r) => r.step === "Conversation, day 1")).toEqual({
    step: "Conversation, day 1",
    Device: 100,
    Organic: 12.5,
  });
  expect(funnel.find((r) => r.step === "Conversation, week 1")).toEqual({
    step: "Conversation, week 1",
    Device: 100,
    Organic: 25,
  });
});

it("emits trialConversion series and headline 7d pp delta plus grossMargin headline", () => {
  const nowDate = new Date("2026-12-30T12:00Z");
  const finops: FinopsHistory = {
    mrr: {},
    paying: {},
    payingCustomers: {},
    nonUsdPaying: {},
    refreshed: {},
    trialConversion: {
      "2026-12-21": {
        organicPct: 55.0,
        monthlyPct: 58.0,
        yearlyPct: 48.0,
        headlinePct: 46.0,
        standardTrials: 300,
        longTrials: 50,
        trialingSubs: 500,
      },
      "2026-12-28": {
        organicPct: 52.0,
        monthlyPct: 55.5,
        yearlyPct: 45.0,
        headlinePct: 44.0,
        standardTrials: 320,
        longTrials: 60,
        trialingSubs: 550,
      },
    },
  };
  const rev = revenueFrames({ finops }, null, nowDate);
  expect(rev.trialConversion).toEqual([
    {
      date: "2026-12-21T00:00:00Z",
      organic: 55,
      monthly: 58,
      yearly: 48,
      headline: 46,
      standardTrials: 300,
      activeTrials: 500,
    },
    {
      date: "2026-12-28T00:00:00Z",
      organic: 52,
      monthly: 55.5,
      yearly: 45,
      headline: 44,
      standardTrials: 320,
      activeTrials: 550,
    },
  ]);
  const head = headlineFrames({ finops }, null, nowDate);
  expect(head.trialConversion).toEqual([
    { date: "2026-12-21T00:00:00Z", value: 55 },
    { date: "2026-12-28T00:00:00Z", value: 52 },
  ]);
  expect(head.strip_revenue[0].trialConversion).toBe(
    `▼\u00a03.0\u00a0pp${BAD_MARK}`
  );
  expect(Object.keys(head.strip_revenue[0])).toEqual([
    "mrr",
    "trialConversion",
    "hardware",
  ]);
  expect(Object.keys(head.strip_health[0])).toEqual([
    "softwareProfit",
    "grossMargin",
  ]);
});

it("emits null trialConversion headline instead of borrowing an older day when newest organic rate is null", () => {
  const nowDate = new Date("2026-12-30T12:00Z");
  const finops: FinopsHistory = {
    mrr: {},
    paying: {},
    payingCustomers: {},
    nonUsdPaying: {},
    refreshed: {},
    trialConversion: {
      "2026-12-27": {
        organicPct: 54.0,
        headlinePct: 45.0,
        standardTrials: 300,
        longTrials: 50,
        trialingSubs: 500,
      },
      "2026-12-28": {
        organicPct: null,
        headlinePct: 40.0,
        standardTrials: 10,
        longTrials: 50,
        trialingSubs: 510,
      },
    },
  };
  const head = headlineFrames({ finops }, null, nowDate);
  expect(head.trialConversion).toEqual([
    { date: "2026-12-29T00:00:00Z", value: null },
  ]);
  expect(head.strip_revenue[0].trialConversion).toBe("—");
});

it("loads the fresh meter headline for /series/headline in legacy rollback mode", async () => {
  vi.stubEnv("OMI_TV_COST_SOURCE", "legacy");
  try {
    resetSeriesCache();
    const s = sources();
    const meterAt = new Date(now.getTime() - 30 * 60_000).toISOString();
    s.meter = async () => ({
      asOf: meterAt,
      variableMarginPct: 48.5,
      allInMarginPct: 30.0,
      basisVersion: "2026-11-28.1",
    });
    const payload = await seriesPayload(
      "headline",
      Promise.resolve(null),
      now,
      s
    );
    expect(payload.frames.grossMargin.at(-1)?.value).toBe(48.5);
  } finally {
    vi.unstubAllEnvs();
    resetSeriesCache();
  }
});

it("loads the ledger leg on /series/revenue in ledger mode for trialConversion fallback", async () => {
  vi.stubEnv("OMI_TV_COST_SOURCE", "ledger");
  try {
    resetSeriesCache();
    const s = sources();
    s.ledger = async () => ({
      lines: [],
      margin: [
        {
          day: "2026-10-13",
          basisVersion: "2026-11-28.1",
          currentBasis: true,
          complete: true,
          variableUsd: 100,
          allInUsd: 150,
          memoUsd: 0,
          mrrUsd: 9000,
          revenueDayUsd: 300,
          variableMarginPct: 66.7,
          allInMarginPct: 50.0,
          variableUsd7d: 100,
          allInUsd7d: 150,
          revenueDayUsd7d: 300,
          variableMarginPct7d: 66.7,
          allInMarginPct7d: 50.0,
          trialConversionRateOrganic: 0.54,
        },
      ],
    });
    const payload = await seriesPayload(
      "revenue",
      Promise.resolve(null),
      now,
      s
    );
    expect(payload.frames.trialConversion).toEqual([
      {
        date: "2026-10-13T00:00:00Z",
        organic: 54,
        monthly: null,
        yearly: null,
        headline: null,
        standardTrials: null,
        activeTrials: null,
      },
    ]);
  } finally {
    vi.unstubAllEnvs();
    resetSeriesCache();
  }
});
