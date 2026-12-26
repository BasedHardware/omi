// @vitest-environment node
import { Readable } from "node:stream";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { computeInfraCosts } from "@/app/api/omi/stats/infra-costs/route";
import { computeProfitability } from "@/app/api/omi/stats/profitability/route";

vi.mock("@/lib/auth", () => ({}));
vi.mock("@/lib/payload-cache", () => ({}));
vi.mock("@/lib/posthog", () => ({}));
vi.mock("@/lib/stripe", () => ({ getOptionalStripeRead: () => null }));
vi.mock("@/lib/stripe-subscriptions", () => ({}));
vi.mock("@/lib/services/gcp-billing", () => ({
  fetchGcpBilling: async () => null,
}));
vi.mock("@/lib/services/provider-costs", () => ({
  fetchAnthropicDailyCosts: async () => null,
  fetchOpenAiDailyCosts: async () => null,
}));

const today = "2026-12-20";
const user = (uid: string, creationTime = today) => ({
  uid,
  metadata: { creationTime },
});
const token = (uid: string, id: string, day: number) => ({
  id,
  ref: { parent: { parent: { id: uid } } },
  get: () => new Date(Date.UTC(2026, 11, day)),
});
let failed = "";
const snapshot = vi.fn();

function* rows(name: string) {
  if (name === "fcm_tokens") {
    yield token("a", "macos_x", 15);
    yield token("a", "ios_x", 12);
    yield token("b", "android_x", 13);
    yield token("a", "macos_y", 10);
    yield token("c", "ios_y", 11);
  } else if (name === "llm_usage") {
    yield {
      data: () => ({
        date: today,
        desktop_chat: { cost_usd: 2 },
        desktop_chat_omi: { cost_usd: 2 },
      }),
    };
    yield {
      data: () => ({
        date: today,
        mobile_chat: { cost_usd: 3 },
        other: { cost_usd: 0.5 },
      }),
    };
  }
  if (failed === name) throw new Error("interrupted");
}

vi.mock("@/lib/firebase/admin", () => ({
  getDb: () => ({
    collectionGroup: (name: string) => ({
      select() {
        return this;
      },
      where() {
        return this;
      },
      stream: () => Readable.from(rows(name)),
      get: async () => {
        snapshot(name);
        return { docs: Array.from(rows(name)) };
      },
    }),
  }),
  getAdminAuth: () => ({
    listUsers: async (_size: number, next?: string) => {
      if (!next)
        return {
          users: [user("a"), user("c", "2026-01-01")],
          pageToken: "next",
        };
      if (failed === "auth") throw new Error("interrupted");
      return { users: [user("d"), user("b"), user("invalid", "bad")] };
    },
  }),
}));

beforeEach(() => {
  failed = "";
  snapshot.mockClear();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(today));
  vi.stubEnv("POSTHOG_PERSONAL_API_KEY", "");
  vi.stubEnv("POSTHOG_PROJECT_ID", "");
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const profit = () =>
  computeProfitability({ days: 1, desktopCost: 0.2, mobileCost: 0.2 });
const infra = () => computeInfraCosts({ days: 1, overheadMonthly: 0 });

it("aggregates both scans without retaining a full query snapshot", async () => {
  const usage = await infra();
  const result = await profit();
  expect(usage.summary.perUserLlmUsd).toBe(5.5);
  expect(usage.summary.coverage?.trackedLlm).toBe(true);
  expect(result.users).toEqual([
    { date: today, desktop: 1, mobile: 1, total: 2 },
  ]);
  expect(result.cumulativeUsers).toEqual([
    { date: today, desktop: 1, mobile: 2, total: 3 },
  ]);
  expect(result.summary.totalUsersUnknown).toBe(1);
  expect(snapshot).not.toHaveBeenCalled();
});

it("discards incomplete cost totals", async () => {
  failed = "llm_usage";
  const { summary } = await infra();
  expect(summary.coverage?.trackedLlm).toBe(false);
  expect(summary.partial).toBe(true);
  expect(summary.perUserLlmUsd).toBe(0);
});

it("discards incomplete platform attribution and keeps auth counts", async () => {
  failed = "fcm_tokens";
  const { summary } = await profit();
  expect(summary.sources.firestoreTokens).toBe(false);
  expect(summary.partial).toBe(true);
  expect(summary.totalUsersUnknown).toBe(4);
});

it("discards earlier signup pages if a later page fails", async () => {
  failed = "auth";
  const { summary } = await profit();
  expect(summary.sources.firebaseAuth).toBe(false);
  expect(summary.partial).toBe(true);
  expect(summary.totalUsersDesktop).toBe(0);
  expect(summary.totalUsersMobile).toBe(0);
});
