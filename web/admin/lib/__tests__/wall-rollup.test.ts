import { afterEach, expect, it, vi } from "vitest";
import {
  anonymize,
  closedDay,
  dailyExtractQuery,
  extractDay,
  hashId,
  keyId,
  PAGE_SIZE,
} from "../wall-rollup-extract";
import { assembleSeries, legJobs, SeriesSources } from "../wall-series";
import { datesForRun, writeDay } from "../../jobs/omi-tv-rollup/writer";
import type { WallPayload } from "../wall-metrics";

const key = "test-only-secret-of-at-least-32-bytes";
const day = "2026-10-12",
  end = new Date("2026-10-13T00:00Z");
const feature = (cursor = "z", kind = "marker"): unknown[] => [
  "raw-person-never-persist",
  kind,
  "ios",
  "2026-09-01 12:00:00",
  "2026-10-12 23:59:00",
  "2026-10-12 23:59:00",
  day,
  41,
  false,
  "",
  false,
  false,
  1,
  cursor,
];
afterEach(() => vi.unstubAllEnvs());

it("hashes resolved person IDs with a domain-separated key; raw IDs never persist", () => {
  const row = anonymize(day, feature(), key);
  expect(row.actor).toMatch(/^[a-f0-9]{64}$/);
  expect(JSON.stringify(row)).not.toContain("raw-person");
  expect(hashId(key, "x")).not.toBe(hashId(key, "x", "row"));
  expect(keyId(key)).not.toBe(keyId(key + "rotation"));
  expect(() => hashId("", "x")).toThrow();
  expect(row.latest).toBe("2026-10-12T23:59:00.000Z");
  expect(() => closedDay("2026-02-30")).toThrow();
  expect(() => closedDay("2026-10-13", end)).toThrow();
});
it("preserves microseconds for exact recency and signup-window boundaries", () => {
  const r = feature("u", "identity");
  r[3] = "2026-10-01 12:00:00.900001";
  r[4] = "2026-10-01 12:00:00.900002";
  r[5] = "2026-10-08 12:00:00.100001";
  const row = anonymize(day, r, key);
  expect(row.anchor).toBe("2026-10-01T12:00:00.900001Z");
  expect(row.first_at).toBe("2026-10-01T12:00:00.900002Z");
  expect(row.latest).toBe("2026-10-08T12:00:00.100001Z");
  expect(dailyExtractQuery(day, "", "activity")).toContain(
    "dateDiff('microsecond',anchor,qt)/86400000000"
  );
});
it("keeps profileless identity observations instead of aborting the day", () => {
  const personless = feature("n", "identity");
  personless[3] = null;
  const row = anonymize(day, personless, key);
  expect(row.anchor).toBeNull();
  expect(row.kind).toBe("identity");
  // HogQL's stringified null ("null") and epoch sentinels must also stay null.
  const textNull = feature("t", "identity");
  textNull[3] = "null";
  expect(anonymize(day, textNull, key).anchor).toBeNull();
  const epoch = feature("e", "identity");
  epoch[3] = "1970-01-01 00:00:00";
  expect(anonymize(day, epoch, key).anchor).toBeNull();
});
it("extracts closed days with a one-day MCP probe and keyset pages, never OFFSET", () => {
  const sql = dailyExtractQuery(day, "a'\\b");
  const starts = Array.from(
    sql.matchAll(/timestamp >= toDateTime\('([^']+)'/g)
  ).map((m) => m[1]);
  expect(new Set(starts)).toEqual(new Set(["2026-10-12 00:00:00"]));
  expect(sql).toContain("timestamp < toDateTime('2026-10-13 00:00:00'");
  expect(sql).toContain(`LIMIT ${PAGE_SIZE}`);
  expect(sql).not.toContain("OFFSET");
  expect(sql).not.toContain("email");
  expect(sql).toContain("person.created_at");
});
it("does not accept truncated/default-capped, nonadvancing or unreceipted days", async () => {
  const empty = { results: [], sourceRefreshedAt: end.toISOString() };
  const query = vi.fn(async (sql: string) =>
    sql.includes("'marker' kind")
      ? { results: [feature()], sourceRefreshedAt: end.toISOString() }
      : empty
  );
  expect((await extractDay(day, key, query)).rows).toHaveLength(1);
  await expect(extractDay(day, key, async () => empty)).rejects.toThrow(
    "receipt missing"
  );
  await expect(
    extractDay(day, key, async () => ({
      results: [feature("z", "identity"), feature("a", "identity")],
      sourceRefreshedAt: end.toISOString(),
    }))
  ).rejects.toThrow("cursor");
  await expect(
    extractDay(day, key, async () => ({ results: [], sourceRefreshedAt: "" }))
  ).rejects.toThrow("watermark");
});
it("finishes multi-page extraction with a shared page budget across feature kinds", async () => {
  const page = Array.from({ length: PAGE_SIZE }, (_, i) =>
    feature(String(i).padStart(8, "0"), "identity")
  );
  const query = vi
    .fn(async (sql: string) => ({
      results: sql.includes("'marker' kind") ? [feature()] : [],
      sourceRefreshedAt: end.toISOString(),
    }))
    .mockResolvedValueOnce({
      results: page,
      sourceRefreshedAt: end.toISOString(),
    });
  const result = await extractDay(day, key, query);
  expect(result.pages).toBe(6);
  expect(query.mock.calls[1][0]).toContain("00004999");
}, 60_000); // Full production-size page under background CPU/IO scheduling.
it("daily repair is capped and explicit backfills always extract exactly one day", () => {
  expect(datesForRun(end, new Set())).toEqual([
    "2026-10-12",
    "2026-10-11",
    "2026-10-10",
    "2026-09-29",
    "2026-09-30",
  ]);
  expect(datesForRun(end, new Set(), day)).toEqual([day]);
  expect(() => datesForRun(end, new Set(), "2026-10-13")).toThrow();
});
it("excludes sampled days from scheduled repairs and explicit coverage writes", async () => {
  const now = new Date("2026-11-26T00:00Z");
  expect(datesForRun(now, new Set())).toEqual(["2026-11-12", "2026-11-13"]);
  expect(datesForRun(new Date("2026-12-08T00:00Z"), new Set())).toEqual([]);
  expect(() => datesForRun(now, new Set(), "2026-11-23")).toThrow(
    "daily-1 coverage excludes sampled days"
  );
  expect(datesForRun(now, new Set(), "2026-11-22")).toEqual(["2026-11-22"]);
  const extract = vi.fn();
  const dataset = vi.fn();
  const db = { dataset } as unknown as Parameters<typeof writeDay>[0];
  await expect(writeDay(db, "2026-11-23", extract)).rejects.toThrow(
    "daily-1 coverage excludes sampled days"
  );
  expect(extract).not.toHaveBeenCalled();
  expect(dataset).not.toHaveBeenCalled();
});

it("all PostHog legs read HogQL; v2 snapshot wins the last point and split", async () => {
  const query = vi.fn().mockResolvedValue(
    Object.assign(
      [
        [0, "ios", 100, 300, 50, 10],
        [0, "__days_3", 100, 0, 0, 0],
      ],
      { sourceRefreshedAt: end.toISOString() }
    )
  );
  const sources = { query } as unknown as SeriesSources;
  const jobs = legJobs(sources, end);
  for (const leg of [
    "growth",
    "activationHistory",
    "captureSource",
    "retainedHistory",
    "establishedHistory",
    "curve",
    "mauPrior",
    "mauDaily",
  ] as const)
    await jobs[leg]();
  expect(query).toHaveBeenCalled();
  const snapshot = {
    metrics: [
      {
        id: "growth.wau",
        value: 23,
        split: { macos: 3, mobile: 20, other: 0 },
        trend: [
          { date: day, value: 23, split: { macos: 3, mobile: 20, other: 0 } },
        ],
      },
    ],
  } as unknown as WallPayload;
  const frames = assembleSeries(
    "growth",
    { growth: await query() },
    snapshot,
    end
  );
  expect(frames.weekly.at(-1)).toMatchObject({
    total: 23,
    macos: 3,
    mobile: 20,
    other: 0,
  });
});

it("publishes a day and receipt atomically, and never issues replacement SQL after a failed load", async () => {
  const { Writable } = await import("stream");
  vi.stubEnv("CRON_SECRET", key);
  const data = {
    rows: [anonymize(day, feature(), key)],
    refreshedAt: end.toISOString(),
    pages: 1,
  };
  const create = vi.fn().mockResolvedValue([]),
    drop = vi.fn().mockResolvedValue([]);
  const query = vi.fn().mockResolvedValue([]);
  let fail = false;
  const table = {
    create,
    delete: drop,
    getMetadata: async () => [{ schema: { fields: [] } }],
    createWriteStream: () => {
      const stream = new Writable({
        write(_chunk, _encoding, done) {
          done();
        },
        final(done) {
          if (fail) done(new Error("load failed"));
          else {
            stream.emit("complete");
            done();
          }
        },
      });
      return stream;
    },
  };
  const bq = {
    dataset: () => ({ table: () => table }),
    query,
  } as unknown as import("@google-cloud/bigquery").BigQuery;
  await writeDay(bq, day, async () => data);
  const sql = query.mock.calls[0][0].query;
  expect(sql).toContain("BEGIN TRANSACTION;");
  expect(sql).toContain("COMMIT TRANSACTION;");
  expect(sql).toContain(".person_day` WHERE day=@day");
  expect(sql).toContain(".coverage` WHERE day=@day");
  expect(sql).not.toContain("raw-person");
  query.mockClear();
  fail = true;
  await expect(writeDay(bq, day, async () => data)).rejects.toThrow(
    "load failed"
  );
  expect(query).not.toHaveBeenCalled();
  expect(drop).toHaveBeenCalledTimes(2);
});
