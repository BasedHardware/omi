import { NextRequest, NextResponse } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { testIdentity } from "@/lib/__tests__/support/test-identity";
import { GET as affiliates } from "../../affiliates/route";
import { GET, POST } from "../route";
import { FakeFirestore } from "@/lib/__tests__/support/fake-firestore";

const database = vi.hoisted(() => ({ getDb: vi.fn() }));
vi.mock("@/lib/firebase/admin", () => database);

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
const account = {
  id: "acct_test42",
  metadata: { affiliate_id: "42" },
  charges_enabled: true,
  details_submitted: true,
  payouts_enabled: true,
  capabilities: { transfers: "active" },
};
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
  database.getDb.mockReset().mockReturnValue(new FakeFirestore());
  vi.stubGlobal("fetch", upstream.mockReset());
  requireScope.mockReset().mockResolvedValue(testIdentity());
  retrieve.mockReset().mockResolvedValue(account);
  create.mockReset().mockResolvedValue({ id: "tr_test" });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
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
    {
      reason: "sub-cent string",
      pending: [{ ...payout, pending: "15.2500000000000001" }],
    },
    {
      reason: "ambiguous sub-cent alias",
      pending: [{ ...payout, amount: "15.2500000000000001" }],
    },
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

describe("GoAffPro permission errors", () => {
  const denied = "You do not have permission to view pending payments";
  const permission = /lacks permission/;

  it("logs the provider error and explains a scope failure without a refresh loop", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    upstream.mockImplementation(async () =>
      Response.json({ error: `${denied}\u0000\n`, pending: [] })
    );

    const list = await read("affiliate-payouts?action=pending");
    expect(list.status).toBe(502);
    const body = await list.json();
    expect(body).toMatchObject({ payout_holds: [] });
    expect(body.error).toMatch(permission);
    expect(body.error).not.toMatch(/refresh/i);
    expect(logged).toHaveBeenCalledWith(
      `[affiliate-payouts] GET pending failed: GoAffPro reported an unsuccessful operation: ${denied}`
    );

    const transfer = await submit(confirmed);
    expect(transfer.status).toBe(502);
    expect(await transfer.json()).toMatchObject({
      error: expect.stringMatching(permission),
      transfer_started: false,
    });
    expect(create).not.toHaveBeenCalled();

    const detail = await read("affiliates?action=list");
    const rosterError = (await detail.json()).error;
    expect(rosterError).toMatch(permission);
    expect(rosterError).toMatch(/affiliate roster/);
    expect(rosterError).not.toMatch(/payouts/);
    expect(logged).toHaveBeenCalledWith(
      expect.stringContaining(`[affiliates] GET list failed:`)
    );
    logged.mockRestore();
  });

  it("treats an HTTP 403 as a scope failure", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    upstream.mockResolvedValueOnce(new Response(null, { status: 403 }));
    const list = await read("affiliate-payouts?action=pending");
    expect(list.status).toBe(502);
    expect((await list.json()).error).toMatch(permission);
  });

  it("keeps the generic message for other provider failures", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    upstream.mockResolvedValueOnce(Response.json({ error: "unavailable" }));
    const list = await read("affiliate-payouts?action=pending");
    expect((await list.json()).error).toMatch(/Try refreshing/);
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
      reason: "sub-cent commission rounded into the expected balance",
      transactions: [{ ...transaction, amount: "15.254" }],
    },
    {
      reason: "several rounded commissions masking a different exact total",
      transactions: [
        { ...transaction, amount: "10.004" },
        { ...transaction, tx_id: 12, amount: "5.254" },
      ],
    },
    {
      reason: "malformed transaction ID",
      transactions: [{ ...transaction, tx_id: true }],
    },
    {
      reason: "malformed account ID",
      transactions: [{ ...transaction, affiliate_id: [42] }],
    },
    {
      reason: "malformed amount",
      transactions: [{ ...transaction, amount: [15.25] }],
    },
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

  it.each([
    { pending: [payout], success: false },
    { pending: [payout], success: "false" },
    { pending: [payout], success: "0" },
    { pending: [payout], error: "outdated balance" },
    { pending: [{ ...payout, affiliate_id: [42] }] },
  ])("refuses an invalid pending response %j", async (data) => {
    upstream
      .mockResolvedValueOnce(Response.json(data))
      .mockResolvedValueOnce(unpaid());
    const response = await submit(confirmed);
    expect(response.status).toBe(502);
    expect(await response.json()).toMatchObject({ transfer_started: false });
    expect(create).not.toHaveBeenCalled();
  });

  it("refuses an explicit failure alongside apparently valid unpaid rows", async () => {
    upstream
      .mockResolvedValueOnce(Response.json({ pending: [payout] }))
      .mockResolvedValueOnce(
        Response.json({ transactions: [transaction], success: 0 })
      );
    const response = await submit(confirmed);
    expect(response.status).toBe(502);
    expect(create).not.toHaveBeenCalled();
  });

  it("accepts exact decimal cents with trailing zeroes and signed adjustments", async () => {
    upstream
      .mockResolvedValueOnce(Response.json({ pending: [payout] }))
      .mockResolvedValueOnce(
        Response.json({
          transactions: [
            { ...transaction, amount: "15.54000" },
            { ...transaction, tx_id: 12, amount: -0.29 },
          ],
        })
      )
      .mockResolvedValueOnce(Response.json({ success: true }));
    expect((await submit(confirmed)).ok).toBe(true);
    expect(create).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ amount: 1525 }),
      expect.anything()
    );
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
      const response = await submit(confirmed);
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

describe("sub-cent GoAffPro balances (round down)", () => {
  // Shapes measured from live GoAffPro: pending floats with up to 4 decimals,
  // tx amounts as floats or ints, summing exactly to the pending balance.
  function payable(pending: number | string, amounts: (number | string)[]) {
    const rows = { ...payout, pending };
    upstream
      .mockResolvedValueOnce(Response.json({ pending: [rows] }))
      .mockResolvedValueOnce(
        Response.json({
          transactions: amounts.map((amount, index) => ({
            ...transaction,
            tx_id: 100 + index,
            amount,
          })),
        })
      )
      .mockResolvedValueOnce(Response.json({ success: true }));
  }

  it.each([
    { pending: 136.1345, amounts: [100.1, 36.0345], cents: 13613 },
    { pending: 17.415, amounts: [17.415], cents: 1741 },
    { pending: 11.882, amounts: [5.5, 6.382], cents: 1188 },
    { pending: 10.9, amounts: [10, 0.9], cents: 1090 },
    { pending: "69.258", amounts: ["60", "9.258"], cents: 6925 },
  ])(
    "transfers floor($pending) = $cents cents and records GoAffPro's exact amount",
    async ({ pending, amounts, cents }) => {
      payable(pending, amounts);
      const response = await submit({
        ...confirmed,
        expected_amount: cents / 100,
      });
      expect(response.status).toBe(200);
      expect(create).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining({ amount: cents }),
        expect.anything()
      );
      const [url, request] = upstream.mock.calls[2];
      expect(new URL(url).pathname).toMatch(/\/transactions\/pay$/);
      expect(JSON.parse(request.body)).toMatchObject({
        items: [
          {
            affiliate_id: 42,
            amount: Number(pending),
            tx_ids: amounts.map((_, index) => 100 + index),
          },
        ],
      });
    }
  );

  it("lists the rounded-down amount the operator confirms", async () => {
    upstream.mockResolvedValueOnce(
      Response.json({
        pending: [
          { ...payout, pending: 17.415 },
          { ...payout, affiliate_id: 43, pending: 10.0099 },
          { ...payout, affiliate_id: 44, pending: 9.9999 },
        ],
      })
    );
    const response = await read("affiliate-payouts?action=pending");
    expect((await response.json()).affiliates).toMatchObject([
      { affiliate_id: 42, pending_amount: 17.41 },
      { affiliate_id: 43, pending_amount: 10 },
    ]);
  });

  it.each([
    { reason: "0.0001 mismatch", pending: 17.415, amounts: [17.4149] },
    { reason: "7 decimals", pending: 17.415, amounts: ["17.4150001"] },
    { reason: "exponent string", pending: 17.415, amounts: ["1.7415e1"] },
    { reason: "exponent number", pending: 17.415, amounts: [17.415, 1e-7] },
    { reason: "NaN", pending: 17.415, amounts: ["NaN"] },
  ])("returns 409 without Stripe for $reason", async ({ pending, amounts }) => {
    payable(pending, amounts);
    const response = await submit({ ...confirmed, expected_amount: 17.41 });
    expect(response.status).toBe(409);
    expect(await response.json()).toMatchObject({ transfer_started: false });
    expect(create).not.toHaveBeenCalled();
  });

  it("refuses a balance that floors below $10 without a transfer", async () => {
    payable(9.9999, [9.9999]);
    const response = await submit({ ...confirmed, expected_amount: 9.99 });
    expect(response.status).toBe(400);
    expect(retrieve).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
  });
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

describe("shared payout receipts", () => {
  it.each([
    { id: "acct_different" },
    { metadata: { affiliate_id: "17" } },
    { metadata: {} },
    { capabilities: { transfers: "inactive" } },
    { payouts_enabled: false },
  ])(
    "shows no transfer and blocks confirmation for an unverified account %j",
    async (changes) => {
      feed();
      retrieve.mockResolvedValue({ ...account, ...changes });
      expect(
        await (await read("affiliate-payouts?action=pending")).json()
      ).toMatchObject({ affiliates: [{ stripe_account_id: null }] });
      expect((await submit(confirmed)).status).toBe(400);
      expect(create).not.toHaveBeenCalled();
    }
  );
  it("does not pick the first of multiple destinations", async () => {
    upstream.mockResolvedValueOnce(
      Response.json({
        pending: [
          {
            ...payout,
            payment_details_data: { a: "acct_test42", b: "acct_next" },
          },
        ],
      })
    );
    expect((await submit(confirmed)).status).toBe(400);
    expect(retrieve).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
  });
  const feed = (transactions = [transaction], balance = 15.25) =>
    upstream.mockImplementation(async (url: string) => {
      const path = new URL(url).pathname;
      if (path.endsWith("/payments/pending"))
        return Response.json({ pending: [{ ...payout, pending: balance }] });
      if (path.endsWith("/transactions/unpaid"))
        return Response.json({ transactions });
      if (path.endsWith("/transactions/pay"))
        return Response.json({ success: 1 });
      throw new Error("Unexpected endpoint");
    });
  it.each(["true", "1"])(
    "closes the payout hold when GoAffPro acknowledges payment with %j",
    async (success) => {
      upstream
        .mockResolvedValueOnce(Response.json({ pending: [payout] }))
        .mockResolvedValueOnce(unpaid())
        .mockResolvedValueOnce(Response.json({ success }));

      const response = await submit(confirmed);
      expect(response.status).toBe(200);
      expect(await response.json()).toEqual({
        success: true,
        transfer_id: "tr_test",
      });
      expect(create).toHaveBeenCalledTimes(1);

      upstream.mockResolvedValueOnce(Response.json({ pending: [] }));
      const refreshed = await read("affiliate-payouts?action=pending");
      expect(await refreshed.json()).toMatchObject({ payout_holds: [] });
    }
  );
  it("allows just one operator to transfer even on simultaneous confirmation", async () => {
    feed();
    const attempts = await Promise.all([submit(confirmed), submit(confirmed)]);
    expect(attempts.map((r) => r.status).sort()).toEqual([200, 409]);
    expect(await attempts.find((r) => r.status === 409)!.json()).toMatchObject({
      review_required: true,
      transfer_started: false,
    });
    expect(create).toHaveBeenCalledTimes(1);
  });
  it("blocks overlapping transactions even when the total changes but allows a new set for the same amount", async () => {
    feed();
    expect((await submit(confirmed)).status).toBe(200);
    feed([transaction, { ...transaction, tx_id: 12, amount: 5 }], 20.25);
    expect(
      (await submit({ ...confirmed, expected_amount: 20.25 })).status
    ).toBe(409);
    feed([{ ...transaction, tx_id: 12 }]);
    expect((await submit(confirmed)).status).toBe(200);
    expect(create).toHaveBeenCalledTimes(2);
    expect(create.mock.calls[1][1].idempotencyKey).not.toEqual(
      create.mock.calls[0][1].idempotencyKey
    );
  });
  it("retains an unknown transfer across a new session and a completely different feed", async () => {
    feed();
    create.mockRejectedValueOnce(new Error("Lost Stripe response"));
    expect((await submit(confirmed)).status).toBe(500);
    feed([{ ...transaction, tx_id: 77 }]);
    const refreshed = await read("affiliate-payouts?action=pending");
    expect(await refreshed.json()).toEqual({
      affiliates: [],
      payout_holds: [
        {
          affiliate_id: 42,
          amount_cents: 1525,
          opened_at: expect.any(String),
          transfer_id: null,
        },
      ],
    });
    expect((await submit(confirmed)).status).toBe(409);
    expect(create).toHaveBeenCalledTimes(1);
  });
  it("shows the Stripe reference when GoAffPro is throttled after a transfer and on reload", async () => {
    upstream
      .mockResolvedValueOnce(Response.json({ pending: [payout] }))
      .mockResolvedValueOnce(unpaid())
      .mockResolvedValueOnce(limited())
      .mockResolvedValueOnce(limited());
    expect(await (await submit(confirmed)).json()).toMatchObject({
      partial: true,
    });
    const status = await read("affiliate-payouts?action=pending");
    expect(status.status).toBe(429);
    expect(await status.json()).toMatchObject({
      payout_holds: [{ affiliate_id: 42, transfer_id: "tr_test" }],
    });
    expect(create).toHaveBeenCalledTimes(1);
  });
  it("cannot transfer without durable storage or a confirmed destination", async () => {
    feed();
    expect((await submit()).status).toBe(409);
    database.getDb.mockImplementation(() => {
      throw new Error("storage offline");
    });
    expect((await submit(confirmed)).status).toBe(502);
    expect((await read("affiliate-payouts?action=pending")).status).toBe(502);
    expect(create).not.toHaveBeenCalled();
  });
});
