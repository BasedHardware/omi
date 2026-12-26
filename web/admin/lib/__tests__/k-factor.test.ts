import { afterEach, describe, expect, it, vi } from "vitest";

const posthogResults = vi.fn();
vi.mock("@/lib/posthog", () => ({ posthogResults }));

const ENV_KEYS = [
  "POSTHOG_PERSONAL_API_KEY",
  "POSTHOG_PROJECT_ID",
  "POSTHOG_HOST",
] as const;
const originalEnv = Object.fromEntries(
  ENV_KEYS.map((key) => [key, process.env[key]]),
);

function configurePosthog() {
  process.env.POSTHOG_PERSONAL_API_KEY = "phx_test";
  process.env.POSTHOG_PROJECT_ID = "1";
  process.env.POSTHOG_HOST = "https://posthog.test";
}

function nycDate(msAgo = 0): string {
  return new Date(Date.now() - msAgo).toLocaleDateString("en-CA", {
    timeZone: "America/New_York",
  });
}

afterEach(() => {
  vi.resetModules();
  posthogResults.mockReset();
  for (const key of ENV_KEYS) {
    if (originalEnv[key] == null) delete process.env[key];
    else process.env[key] = originalEnv[key];
  }
});

async function compute(platform?: "all" | "macos" | "mobile") {
  const { computeKFactor } = await import(
    "@/app/api/omi/stats/k-factor/posthog/route"
  );
  return computeKFactor(30, platform);
}

function capturedQueries(): string[] {
  return posthogResults.mock.calls.map(([, , , query]) => query as string);
}

describe("computeKFactor viral signals", () => {
  it("is unavailable when PostHog credentials are missing", async () => {
    delete process.env.POSTHOG_PERSONAL_API_KEY;
    delete process.env.POSTHOG_PROJECT_ID;
    await expect(compute()).resolves.toMatchObject({
      available: false,
      kFactor: null,
      reason: "PostHog credentials not configured.",
    });
    expect(posthogResults).not.toHaveBeenCalled();
  });

  it("counts only friend signups and summary shares as viral signals", async () => {
    configurePosthog();
    posthogResults.mockResolvedValue([]);
    const payload: any = await compute("macos");
    expect(payload.available).toBe(true);
    expect(payload).not.toHaveProperty("funnel");
    expect(payload.summary).not.toHaveProperty("referral");
    expect(payload.daily[0]).not.toHaveProperty("referral");
    for (const q of capturedQueries()) {
      expect(q).not.toContain("Referral");
      expect(q).not.toContain("desktop_operator_month_v1");
    }
  });

  it("scopes the macOS board to macOS client events with NYC day buckets", async () => {
    configurePosthog();
    posthogResults.mockResolvedValue([]);
    await compute("macos");
    const queries = capturedQueries();
    const friendQuery = queries.find((q) =>
      q.includes("Onboarding How Did You Hear"),
    )!;
    expect(friendQuery).toContain("properties.source = 'Friend'");
    expect(friendQuery).toContain("properties.$os_name = 'macOS'");
    const sharesQuery = queries.find((q) => q.includes("Share Action"))!;
    expect(sharesQuery).toContain("properties.category = 'conversation'");
    // Delivered share emails are recorded server-side without an OS — the
    // event name itself is the platform scope.
    expect(sharesQuery).toContain("Conversation Summary Shared");
    for (const q of queries.filter((q) => q.includes("toDate"))) {
      expect(q).toContain("America/New_York");
    }
  });

  it("scopes the mobile board to mobile shares", async () => {
    configurePosthog();
    posthogResults.mockResolvedValue([]);
    await compute("mobile");
    const queries = capturedQueries();
    const sharesQuery = queries.find((q) => q.includes("Conversation Shared"))!;
    expect(sharesQuery).toContain("'iOS', 'Android', 'iPadOS'");
    expect(sharesQuery).not.toContain("Conversation Summary Shared");
  });

  it("computes k-factor as viral events per new user and exposes daily and weekly trackers", async () => {
    configurePosthog();
    const today = nycDate();
    posthogResults.mockImplementation(async (_h, _p, _k, query: string) => {
      if (query.includes("Onboarding How Did You Hear")) {
        return query.includes("INTERVAL 7 DAY") ? [[1, 3]] : [[today, 2]].map((r) => r);
      }
      if (query.includes("Share Action") || query.includes("Conversation Shared")) {
        return query.includes("INTERVAL 7 DAY") ? [[2, 6]] : [[today, 4]];
      }
      if (query.includes("min_ts")) {
        return query.includes("INTERVAL 7 DAY") ? [[10, 40]] : [[today, 10]];
      }
      return [];
    });
    const payload: any = await compute("macos");

    const lastDaily = payload.daily[payload.daily.length - 1];
    expect(lastDaily.date).toBe(today);
    // Rolling last-24h replaces the partial calendar day.
    expect(lastDaily.friend).toBe(2);
    expect(lastDaily.shares).toBe(4);
    expect(lastDaily.viralEvents).toBe(6);
    expect(lastDaily.newUsers).toBe(10);
    expect(lastDaily.kFactor).toBeCloseTo(0.6);

    // Weekly tracker exists and its last bucket is the rolling trailing 7d.
    const lastWeekly = payload.weekly[payload.weekly.length - 1];
    expect(lastWeekly.friend).toBe(3);
    expect(lastWeekly.shares).toBe(6);
    expect(lastWeekly.newUsers).toBe(40);
    expect(lastWeekly.kFactor).toBeCloseTo(9 / 40);

    // Window k-factor = total viral events / total new users.
    expect(payload.summary.kFactor).toBe(payload.kFactor);
    expect(payload.kFactor).toBeGreaterThan(0);
  });

  it("never double-counts the hours a rolling 24h window shares with yesterday", async () => {
    configurePosthog();
    const today = nycDate();
    const yesterday = nycDate(86_400_000);
    posthogResults.mockImplementation(async (_h, _p, _k, query: string) => {
      if (query.includes("Onboarding How Did You Hear")) {
        // 5 signups yesterday + 1 today; the trailing 24h window sees 4 of
        // them (3 of yesterday's late-evening ones plus today's).
        return query.includes("INTERVAL 7 DAY") ? [[4, 6]] : [[yesterday, 5], [today, 1]];
      }
      if (query.includes("Share Action")) {
        return query.includes("INTERVAL 7 DAY") ? [[0, 0]] : [];
      }
      if (query.includes("min_ts")) {
        return query.includes("INTERVAL 7 DAY") ? [[10, 20]] : [[yesterday, 10], [today, 10]];
      }
      return [[0]];
    });
    const payload: any = await compute("macos");

    // Chart: the newest bar is the full rolling window…
    const lastDaily = payload.daily[payload.daily.length - 1];
    expect(lastDaily.friend).toBe(4);
    // …but the 30d summary stays the sum of calendar days (5 + 1), NOT the
    // calendar days with today swapped for the overlapping 24h window (5 + 4).
    expect(payload.summary.friend).toBe(6);
    // Weekly calendar buckets are aggregated pre-override too: everything but
    // the last (rolling trailing 7d) bucket sums calendar values.
    const weeklySum = payload.weekly.reduce(
      (acc: number, w: any) => acc + w.friend,
      0,
    );
    const lastWeekly = payload.weekly[payload.weekly.length - 1];
    expect(lastWeekly.friend).toBe(6); // trailing-7d query value, a replacement
    if (payload.weekly.length > 1) {
      expect(weeklySum - lastWeekly.friend).toBeLessThanOrEqual(6);
    }
  });
});
