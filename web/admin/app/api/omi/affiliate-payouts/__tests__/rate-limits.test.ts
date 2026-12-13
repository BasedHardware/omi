import { NextRequest, NextResponse } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { testIdentity } from "@/lib/__tests__/support/test-identity";
import { GET as affiliates } from "../../affiliates/route";
import { GET, POST } from "../route";

const { requireScope, retrieve, create } = vi.hoisted(() => ({
  requireScope: vi.fn(),
  retrieve: vi.fn(),
  create: vi.fn(),
}));
vi.mock("@/lib/auth", () => ({ requireScope }));
vi.mock("@/lib/stripe", () => ({
  getStripeRead: () => ({ accounts: { retrieve } }),
  getStripe: () => ({ transfers: { create } }),
}));

const api = "https://admin.test/api/omi";
const payout = {
  affiliate_id: 42,
  pending: 15.25,
  payment_details_data: JSON.stringify({ account: "acct_test42" }),
};
const transaction = {
  tx_id: 11,
  amount: 15.25,
  currency: "USD",
  affiliate_id: 42,
};
const unpaid = () => Response.json({ transactions: [transaction] });
const confirmed = {
  expected_amount: 15.25,
  expected_destination: "acct_test42",
};
const upstream = vi.fn();
const privateDetail = "synthetic provider diagnostics";
function limited() {
  return Response.json(
    { error: privateDetail, retry_after: 26 },
    { status: 429 }
  );
}

function read(query: string) {
  const handler = query.startsWith("affiliates?") ? affiliates : GET;
  return handler(new NextRequest(`${api}/${query}`));
}

function submit(expected: Partial<typeof confirmed> = {}) {
  return POST(
    new NextRequest(`${api}/affiliate-payouts`, {
      method: "POST",
      body: JSON.stringify({
        action: "transfer",
        affiliate_id: 42,
        ...expected,
      }),
    })
  );
}

beforeEach(() => {
  vi.stubGlobal("fetch", upstream.mockReset());
  requireScope.mockReset().mockResolvedValue(testIdentity());
  retrieve
    .mockReset()
    .mockResolvedValue({ charges_enabled: true, details_submitted: true });
  create.mockReset().mockResolvedValue({ id: "tr_test" });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("affiliate reads", () => {
  it("reads the documented string balance without making up earned or paid totals", async () => {
    upstream.mockResolvedValueOnce(
      Response.json({ pending: [{ affiliate_id: "42", amount: "15.25" }] })
    );
    const response = await read("affiliate-payouts?action=pending");
    expect(await response.json()).toMatchObject({
      affiliates: [
        {
          affiliate_id: 42,
          pending_amount: 15.25,
          total_earned: null,
          total_paid: null,
        },
      ],
    });
    expect(create).not.toHaveBeenCalled();
  });

  it.each([
    { reason: "missing balance", pending: [{ affiliate_id: 42 }] },
    { reason: "invalid balance", pending: [{ ...payout, pending: "" }] },
    { reason: "conflicting amounts", pending: [{ ...payout, amount: 29 }] },
    { reason: "duplicate affiliate", pending: [payout, payout] },
  ])("fails visibly for $reason on list and preflight", async ({ pending }) => {
    upstream.mockImplementation(async () => Response.json({ pending }));
    expect((await read("affiliate-payouts?action=pending")).status).toBe(502);
    const response = await submit(confirmed);
    expect(await response.json()).toMatchObject({ transfer_started: false });
    expect(create).not.toHaveBeenCalled();
  });

  it("loads one pending list and only fetches orders for the requested affiliate", async () => {
    upstream.mockResolvedValueOnce(
      Response.json({
        pending: [
          payout,
          { ...payout, affiliate_id: 43, pending: 12 },
          { ...payout, affiliate_id: 44, pending: 6 },
        ],
      })
    );
    const list = await read("affiliate-payouts?action=pending");
    expect(upstream).toHaveBeenCalledTimes(1);
    expect(await list.json()).toMatchObject({
      affiliates: [
        { affiliate_id: 42, total_orders: null },
        { affiliate_id: 43, total_orders: null },
      ],
    });

    const ad = { landing_page: "https://example.test/?gclid=test" };
    upstream.mockResolvedValueOnce(
      Response.json({
        orders: [{ conversion_details: ad }, {}],
        total_results: 2,
      })
    );
    const orders = await read(
      "affiliate-payouts?action=orders&affiliate_id=42"
    );
    expect(upstream).toHaveBeenCalledTimes(2);
    expect(
      new URL(upstream.mock.calls[1][0]).searchParams.get("affiliate_id")
    ).toBe("42");
    expect(await orders.json()).toMatchObject({
      total_orders: 2,
      ad_orders: 1,
      organic_orders: 1,
    });
    expect(create).not.toHaveBeenCalled();
  });

  it.each([
    ["affiliates?action=list", "/affiliates"],
    ["affiliates?action=detail&id=42", "/orders"],
    ["affiliates?action=detail&id=42", "/payments/pending"],
    ["affiliate-payouts?action=pending", "/payments/pending"],
    ["affiliate-payouts?action=orders&affiliate_id=42", "/orders"],
  ])("reports 429 for %s when %s is limited", async (query, path) => {
    upstream.mockImplementation(async (url: string) => {
      if (new URL(url).pathname.endsWith(path)) return limited();
      return Response.json({
        affiliates: [{ id: 42 }],
        pending: [payout],
        total_results: 2,
      });
    });
    const response = await read(query);
    expect(response.status).toBe(429);
    expect(response.headers.get("Retry-After")).toBe("26");
    const body = await response.json();
    expect(body).toMatchObject({ retry_after: 26, error: expect.any(String) });
    expect(JSON.stringify(body)).not.toContain(privateDetail);
  });
});

describe("affiliate identity and missing data", () => {
  it("does not display another affiliate's details", async () => {
    upstream.mockResolvedValueOnce(Response.json({ affiliates: [{ id: 99 }] }));
    const response = await read("affiliates?action=detail&id=42");
    expect(response.status).toBe(404);
    expect(upstream).toHaveBeenCalledTimes(1);
  });

  it("rejects a balance for another affiliate", async () => {
    upstream
      .mockResolvedValueOnce(Response.json({ affiliates: [{ id: "42" }] }))
      .mockResolvedValueOnce(Response.json({ total_results: 3 }))
      .mockResolvedValueOnce(
        Response.json({ pending: [{ affiliate_id: 100, pending: 110 }] })
      );
    const response = await read("affiliates?action=detail&id=42");
    expect(response.status).toBe(502);
    expect(await response.json()).not.toHaveProperty("stats");
  });

  it("does not invent historical totals when there is no pending payout", async () => {
    upstream
      .mockResolvedValueOnce(Response.json({ affiliates: [{ id: 42 }] }))
      .mockResolvedValueOnce(Response.json({ orders: [{ id: 1 }] }))
      .mockResolvedValueOnce(Response.json({ pending: [] }));
    const response = await read("affiliates?action=detail&id=42");
    expect(await response.json()).toMatchObject({
      stats: {
        pending_amount: 0,
        total_paid: null,
        total_earned: null,
        total_orders: null,
      },
    });
  });

  it.each([502, 429])(
    "honors the longer limit despite a concurrent %s",
    async (status) => {
      upstream
        .mockResolvedValueOnce(Response.json({ affiliates: [{ id: 42 }] }))
        .mockResolvedValueOnce(Response.json({ retry_after: 3 }, { status }))
        .mockResolvedValueOnce(limited());
      const response = await read("affiliates?action=detail&id=42");
      expect(response.status).toBe(429);
      expect(response.headers.get("Retry-After")).toBe("26");
    }
  );

  it("does not confuse a malformed listing with an empty one", async () => {
    upstream.mockResolvedValueOnce(Response.json({ error: "unavailable" }));
    expect((await read("affiliates?action=list")).status).toBe(502);
  });
});

describe("affiliate transfers", () => {
  it("distinguishes an unavailable preflight from a lost Stripe response", async () => {
    upstream.mockResolvedValueOnce(new Response(null, { status: 503 }));
    const early = await submit(confirmed);
    expect(early.status).toBe(502);
    expect(await early.json()).toMatchObject({ transfer_started: false });
    expect(create).not.toHaveBeenCalled();

    upstream.mockResolvedValueOnce(Response.json({ pending: [payout] }));
    upstream.mockResolvedValueOnce(unpaid());
    create.mockRejectedValueOnce(new Error("disconnected"));
    const uncertain = await submit(confirmed);
    expect(uncertain.status).toBe(500);
    expect((await uncertain.json()).transfer_started).not.toBe(false);
    expect(create).toHaveBeenCalledTimes(1);
  });

  it.each([
    { success: false, error: privateDetail },
    { error: privateDetail },
    {},
  ])(
    "preserves the Stripe receipt if HTTP 200 does not confirm reconciliation (%j)",
    async (receipt) => {
      upstream
        .mockResolvedValueOnce(Response.json({ pending: [payout] }))
        .mockResolvedValueOnce(unpaid())
        .mockResolvedValueOnce(Response.json(receipt));
      const response = await submit(confirmed);
      const body = await response.json();
      expect(body).toMatchObject({
        success: true,
        partial: true,
        transfer_id: "tr_test",
      });
      expect(JSON.stringify(body)).not.toContain(privateDetail);
      expect(create).toHaveBeenCalledTimes(1);
    }
  );

  it.each([
    ["wrong affiliate", { ...payout, affiliate_id: 7 }],
    ["changed amount", { ...payout, pending: 15.26 }],
    [
      "changed destination",
      { ...payout, payment_details_data: { account: "acct_other" } },
    ],
  ])("stops before Stripe for a %s", async (_, entry) => {
    upstream.mockResolvedValueOnce(Response.json({ pending: [entry] }));
    const result = await submit(confirmed);
    expect(result.status).toBeGreaterThanOrEqual(400);
    expect(result.status).toBeLessThan(500);
    expect(retrieve).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
  });

  it("distinguishes a pre-transfer 429 and honors a header-only delay", async () => {
    upstream.mockResolvedValueOnce(
      new Response(privateDetail, {
        status: 429,
        headers: { "Retry-After": "26" },
      })
    );
    const response = await submit();
    expect(response.status).toBe(429);
    expect(response.headers.get("Retry-After")).toBe("26");
    const body = await response.json();
    expect(body).toMatchObject({ transfer_started: false, retry_after: 26 });
    expect(JSON.stringify(body)).not.toContain(privateDetail);
    expect(upstream).toHaveBeenCalledTimes(1);
    expect(create).not.toHaveBeenCalled();
  });

  it("does not send money if the unpaid transaction list is throttled", async () => {
    upstream
      .mockResolvedValueOnce(Response.json({ pending: [payout] }))
      .mockResolvedValueOnce(limited());
    const response = await submit(confirmed);
    expect(response.status).toBe(429);
    expect(await response.json()).toMatchObject({
      transfer_started: false,
      retry_after: 26,
    });
    expect(create).not.toHaveBeenCalled();
  });

  it.each([
    { reason: "unpaid list empty", transactions: [] },
    {
      reason: "other affiliate",
      transactions: [{ ...transaction, affiliate_id: 100 }],
    },
    {
      reason: "amount changed",
      transactions: [{ ...transaction, amount: 16 }],
    },
    {
      reason: "currency mismatch",
      transactions: [{ ...transaction, currency: "EUR" }],
    },
    {
      reason: "duplicate IDs",
      transactions: [
        { ...transaction, amount: 10 },
        { ...transaction, amount: 5.25 },
      ],
    },
  ])("stops before Stripe for $reason", async ({ transactions }) => {
    upstream
      .mockResolvedValueOnce(Response.json({ pending: [payout] }))
      .mockResolvedValueOnce(Response.json({ transactions }));
    const response = await submit(confirmed);
    expect(response.status).toBe(409);
    expect(await response.json()).toMatchObject({ transfer_started: false });
    expect(create).not.toHaveBeenCalled();
  });

  it.each(["pay", "success"])(
    "sends Stripe once, then reconciles (%s)",
    async (step) => {
      upstream
        .mockResolvedValueOnce(Response.json({ pending: [payout] }))
        .mockResolvedValueOnce(unpaid())
        .mockResolvedValueOnce(
          step === "pay" ? limited() : Response.json({ success: 1 })
        );
      const response = await submit(step === "success" ? confirmed : undefined);
      expect(response.ok).toBe(true);
      expect(create).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining({
          amount: 1525,
          destination: "acct_test42",
          currency: "usd",
        }),
        expect.objectContaining({ idempotencyKey: expect.any(String) })
      );
      expect(upstream).toHaveBeenCalledTimes(3);
      const body = await response.json();
      expect(body).toMatchObject({ success: true, transfer_id: "tr_test" });
      if (step === "success") {
        expect(body.partial).not.toBe(true);
        const [url, request] = upstream.mock.calls[2];
        expect(new URL(url).pathname).toMatch(/\/transactions\/pay$/);
        expect(request.method).toBe("POST");
        expect(JSON.parse(request.body)).toMatchObject({
          items: [{ affiliate_id: 42, amount: 15.25, tx_ids: [11] }],
        });
      } else {
        expect(body).toMatchObject({ partial: true, retry_after: 26 });
        expect(JSON.stringify(body)).not.toContain(privateDetail);
      }
    }
  );
});

it("returns scope denials before contacting either provider", async () => {
  requireScope.mockImplementation(async () =>
    NextResponse.json({}, { status: 403 })
  );
  expect((await read("affiliates?action=list")).status).toBe(403);
  expect((await read("affiliate-payouts?action=pending")).status).toBe(403);
  expect((await submit()).status).toBe(403);
  expect(requireScope.mock.calls.map(([, scope]) => scope)).toEqual([
    "finance:read",
    "finance:read",
    "finance:write",
  ]);
  expect(upstream).not.toHaveBeenCalled();
  expect(retrieve).not.toHaveBeenCalled();
  expect(create).not.toHaveBeenCalled();
});
