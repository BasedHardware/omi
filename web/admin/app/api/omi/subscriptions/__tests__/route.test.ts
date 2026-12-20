// @vitest-environment node
import { NextRequest, NextResponse } from "next/server";
import { beforeEach, expect, it, vi } from "vitest";
import { GET } from "../route";
import { subscriptionCsv } from "@/lib/subscription-csv";

const mock = vi.hoisted(() => ({
  access: vi.fn(),
  subscriptions: vi.fn(),
  items: vi.fn(),
}));
vi.mock("@/lib/auth", () => ({ requireScope: mock.access }));
vi.mock("@/lib/stripe", () => ({
  getStripeRead: () => ({
    subscriptions: { list: mock.subscriptions },
    subscriptionItems: { list: mock.items },
  }),
}));
const read = (url: string) => GET(new NextRequest("http://localhost" + url));
const item = {
  id: "si_1",
  price: {
    id: "price",
    currency: "usd",
    recurring: { interval: "month", interval_count: 2 },
    unit_amount: 123,
  },
  quantity: 1,
  current_period_start: 12,
  current_period_end: 35,
};
const sub = {
  id: "sub_1",
  customer: { id: "cus_1", deleted: true },
  status: "canceled",
  created: 10,
  metadata: { custom: "should-not-appear" },
  items: { data: [item], has_more: true },
};
beforeEach(() => {
  vi.resetAllMocks();
  mock.access.mockResolvedValue({
    uid: "admin",
    json: (body: unknown, init?: ResponseInit) => NextResponse.json(body, init),
  });
  mock.subscriptions.mockResolvedValue({ data: [sub], has_more: false });
  mock.items.mockResolvedValue({
    data: [{ ...item, id: "si_2", current_period_end: 45 }],
    has_more: false,
  });
});

it("checks finance access before any Stripe reads", async () => {
  mock.access.mockResolvedValue(
    NextResponse.json({ error: "forbidden" }, { status: 403 })
  );
  expect((await read("/api/omi/subscriptions")).status).toBe(403);
  expect(mock.access).toHaveBeenCalledWith(expect.anything(), "finance:read");
  expect(mock.subscriptions).not.toHaveBeenCalled();
});

it("requests canceled records on All, completes nested items, and returns only permitted fields", async () => {
  const response = await read("/api/omi/subscriptions");
  expect(response.headers.get("cache-control")).toContain("no-store");
  expect(mock.subscriptions).toHaveBeenCalledWith(
    expect.objectContaining({ status: "all", limit: 100 })
  );
  expect(mock.items).toHaveBeenCalledWith({
    subscription: "sub_1",
    starting_after: "si_1",
    limit: 100,
  });
  const data = await response.json();
  expect(data.viewer).toBe("admin");
  expect(data.subscriptions[0].customer.email).toBeNull();
  expect(data.subscriptions[0].items.data[1].current_period_end).toBe(45);
  expect(data.subscriptions[0].metadata).toBeUndefined();
});

it("pairs the CSV reader with the actual handler for every page", async () => {
  mock.subscriptions
    .mockResolvedValueOnce({ data: [sub], has_more: true })
    .mockResolvedValueOnce({
      data: [{ ...sub, id: "sub_2", items: { data: [item], has_more: false } }],
      has_more: false,
    });
  const result = await subscriptionCsv({
    read,
    viewer: "admin",
    status: "canceled",
    search: "",
    current: () => true,
    progress: () => {},
  });
  expect(mock.access).toHaveBeenCalledTimes(2);
  expect(mock.subscriptions).toHaveBeenLastCalledWith(
    expect.objectContaining({ status: "canceled", starting_after: "sub_1" })
  );
  expect(result?.matches).toBe(2);
  const csv = await result!.csv.text();
  expect(csv.split("\r\n").filter(Boolean)).toHaveLength(4);
  expect(csv).not.toContain("should-not-appear");
});

it.each(["error", "stalled"])(
  "refuses incomplete item data on %s",
  async (reason) => {
    if (reason === "error")
      mock.items.mockRejectedValue(new Error("sensitive provider detail"));
    else mock.items.mockResolvedValue({ data: [item], has_more: true });
    const res = await read("/api/omi/subscriptions");
    expect(res.status).toBe(502);
    expect(await res.text()).not.toContain("sensitive provider detail");
    expect(mock.items).toHaveBeenCalledTimes(1);
  }
);

it("rejects a duplicate within the same nested item page", async () => {
  const next = { ...item, id: "si_second" };
  mock.items.mockResolvedValue({ data: [next, next], has_more: false });
  expect((await read("/api/omi/subscriptions")).status).toBe(502);
});

it.each([
  "limit=0",
  "limit=101",
  "limit=NaN",
  "status=bad",
  "starting_after=a&ending_before=b",
])("rejects %s before Stripe", async (query) => {
  expect((await read("/api/omi/subscriptions?" + query)).status).toBe(400);
  expect(mock.subscriptions).not.toHaveBeenCalled();
});
