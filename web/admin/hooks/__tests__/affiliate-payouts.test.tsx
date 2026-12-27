import React from "react";
import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AffiliateRequestsProvider } from "../useAffiliateRequests";
import { useAffiliatePayouts } from "../useAffiliatePayouts";
import { useAffiliates } from "../useAffiliates";
import { AllAffiliatesTab } from "@/app/(protected)/dashboard/affiliates/_components/all-affiliates-tab";

const fetchWithAuth = vi.hoisted(() => vi.fn());
vi.mock("../useAuthToken", () => ({
  useAuthFetch: () => ({ token: "fixture", fetchWithAuth }),
}));

const row = {
  affiliate_id: 42,
  name: "Test partner",
  pending_amount: 15.25,
  stripe_account_id: "acct_fixture",
};
const list = () => Response.json({ affiliates: [row] });
const limited = () =>
  Response.json({ transfer_started: false, retry_after: 26 }, { status: 429 });
const wrapper = ({ children }: { children: React.ReactNode }) => (
  <AffiliateRequestsProvider>{children}</AffiliateRequestsProvider>
);

beforeEach(() => {
  fetchWithAuth.mockReset().mockImplementation(async () => list());
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

async function loaded() {
  const { result } = renderHook(useAffiliatePayouts, { wrapper });
  await waitFor(() => expect(result.current.affiliates).toHaveLength(1));
  return result;
}

it("waits for the shared deadline on both tabs and does not replay the transfer", async () => {
  const { result } = renderHook(
    () => ({
      payouts: useAffiliatePayouts(),
      all: useAffiliates({}),
    }),
    { wrapper }
  );
  await waitFor(() =>
    expect(result.current.payouts.affiliates).toHaveLength(1)
  );
  const calls = fetchWithAuth.mock.calls.length;
  vi.useFakeTimers();
  fetchWithAuth.mockResolvedValueOnce(limited());
  await act(async () => {
    const state = result.current.payouts;
    await state.transfer(state.affiliates[0]);
  });
  expect(result.current.all.seconds).toBe(26);
  expect(result.current.payouts.affiliates).toHaveLength(1);
  await act(async () => {
    result.current.all.refresh();
  });
  act(() => vi.advanceTimersByTime(25000));
  expect(result.current.payouts.seconds).toBe(1);
  act(() => vi.advanceTimersByTime(1000));
  expect(result.current.all.seconds).toBe(0);
  expect(fetchWithAuth).toHaveBeenCalledTimes(calls + 1);
  await act(async () => {
    result.current.all.refresh();
  });
  expect(fetchWithAuth).toHaveBeenCalledTimes(calls + 2);
  expect(result.current.all.error).toBeNull();
});

it("keeps loaded affiliates and retries the same page after a load-more failure", async () => {
  const first = { id: 42, name: "First partner" };
  const second = { id: 43, name: "Second partner" };
  fetchWithAuth.mockResolvedValueOnce(
    Response.json({ affiliates: [first], has_more: true })
  );
  render(<AllAffiliatesTab onSelect={vi.fn()} />, { wrapper });
  await screen.findByText(first.name);

  vi.useFakeTimers();
  fetchWithAuth.mockResolvedValueOnce(limited());
  const loadMore = screen.getByRole<HTMLButtonElement>("button", {
    name: "Load more",
  });
  await act(async () => {
    fireEvent.click(loadMore);
  });
  expect(screen.getByRole("status").textContent).toContain("26s");
  expect(screen.getByText(first.name)).toBeTruthy();
  expect(loadMore.disabled).toBe(true);
  const failedUrl = fetchWithAuth.mock.lastCall?.[0];
  expect(failedUrl).toContain("offset=1");

  act(() => vi.advanceTimersByTime(26000));
  expect(loadMore.disabled).toBe(false);
  fetchWithAuth.mockResolvedValueOnce(
    Response.json({ affiliates: [second], has_more: false })
  );
  await act(async () => {
    fireEvent.click(loadMore);
  });
  expect(fetchWithAuth.mock.lastCall?.[0]).toBe(failedUrl);
  expect(screen.getByText(first.name)).toBeTruthy();
  expect(screen.getByText(second.name)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
});

it.each([
  ["sent", () => Response.json({ success: true, transfer_id: "tr_1" }), false],
  [
    "reconciliation",
    () =>
      Response.json({
        success: true,
        partial: true,
        transfer_id: "tr_1",
        retry_after: 26,
      }),
    true,
  ],
  ["dropped response", () => Promise.reject(new Error("offline")), true],
  ["invalid response", () => new Response(""), true],
] as const)(
  "keeps a %s row out of the queue after a stale read",
  async (_, reply, needsReview) => {
    const result = await loaded();
    const partner = result.current.affiliates[0];
    fetchWithAuth.mockImplementationOnce(reply);
    await act(async () => {
      const send = result.current.transfer(partner);
      await result.current.transfer(partner);
      await send;
    });
    expect(result.current.outcomes[42].needsReview).toBe(needsReview);
    expect(result.current.affiliates).toHaveLength(0);
    expect(fetchWithAuth).toHaveBeenCalledTimes(2);
    if (result.current.seconds) {
      expect(result.current.outcomes[42].message).toMatch(
        /tr_1.*Do not pay again/
      );
      vi.spyOn(Date, "now").mockReturnValueOnce(Date.now() + 27000);
    }
    await act(async () => {
      await result.current.refresh();
    });
    expect(fetchWithAuth).toHaveBeenCalledTimes(3);
    expect(result.current.affiliates).toHaveLength(0);
    expect(result.current.outcomes[42]).toBeDefined();
  }
);

it("recovers after a failed read and loads orders only when asked", async () => {
  fetchWithAuth.mockResolvedValueOnce(
    new Response("provider error", { status: 502 })
  );
  const { result } = renderHook(useAffiliatePayouts, { wrapper });
  await waitFor(() => expect(result.current.error).toBeTruthy());
  await act(async () => {
    await result.current.refresh();
  });
  expect(result.current.error).toBeNull();
  expect(fetchWithAuth).toHaveBeenCalledTimes(2);
  fetchWithAuth.mockResolvedValueOnce(
    Response.json({ total_orders: 10, ad_orders: 2, organic_orders: 8 })
  );
  await act(async () => {
    await result.current.loadOrders(42);
  });
  expect(result.current.affiliates[0].total_orders).toBe(10);
  expect(fetchWithAuth.mock.lastCall?.[0]).toContain(
    "action=orders&affiliate_id=42"
  );
});

it.each([409, 502])(
  "requires a fresh list after a known pre-transfer failure (%s)",
  async (status) => {
    const result = await loaded();
    fetchWithAuth.mockResolvedValueOnce(
      Response.json({ transfer_started: false }, { status })
    );
    await act(async () => {
      await result.current.transfer(result.current.affiliates[0]);
    });
    expect(result.current.requiresRefresh).toBe(true);
    expect(result.current.outcomes).toEqual({});
    await act(async () => {
      await result.current.transfer(result.current.affiliates[0]);
    });
    expect(fetchWithAuth).toHaveBeenCalledTimes(2);
    await act(async () => {
      await result.current.refresh();
    });
    expect(result.current.requiresRefresh).toBe(false);
  }
);

it("coalesces concurrent reads in Strict Mode but does not cache a later refresh", async () => {
  const { result } = renderHook(useAffiliatePayouts, {
    wrapper: ({ children }) => (
      <React.StrictMode>
        <AffiliateRequestsProvider>{children}</AffiliateRequestsProvider>
      </React.StrictMode>
    ),
  });
  await waitFor(() => expect(result.current.affiliates).toHaveLength(1));
  expect(fetchWithAuth).toHaveBeenCalledTimes(1);
  await act(async () => {
    await result.current.refresh();
  });
  expect(fetchWithAuth).toHaveBeenCalledTimes(2);
});

it.each([200, 429, 502])(
  "keeps an earlier transfer visible and out of the queue after reload (%i)",
  async (status) => {
    fetchWithAuth.mockResolvedValueOnce(
      Response.json(
        {
          affiliates: [row],
          payout_holds: [
            {
              affiliate_id: 42,
              transfer_id: "tr_saved",
              opened_at: "2026-12-13T02:50:00Z",
              amount_cents: 1525,
            },
          ],
        },
        { status }
      )
    );
    const { result } = renderHook(useAffiliatePayouts, { wrapper });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.outcomes[42].message).toContain("tr_saved");
    expect(result.current.outcomes[42].needsReview).toBe(true);
    expect(result.current.affiliates).toEqual([]);
  }
);
it("prevents a second attempt after another operator reserved the payment", async () => {
  const result = await loaded();
  const stale = result.current.affiliates[0];
  fetchWithAuth.mockResolvedValueOnce(
    Response.json(
      { review_required: true, transfer_started: false },
      { status: 409 }
    )
  );
  await act(async () => {
    await result.current.transfer(stale);
  });
  expect(result.current.outcomes[42].needsReview).toBe(true);
  expect(result.current.affiliates).toEqual([]);
  await act(async () => {
    await result.current.transfer(stale);
  });
  expect(fetchWithAuth).toHaveBeenCalledTimes(2);
});

it("surfaces GoAffPro permission errors in the banner without losing holds", async () => {
  const msg =
    "GoAffPro API token lacks permission for affiliate payouts. Check token scopes in GoAffPro.";
  fetchWithAuth.mockResolvedValueOnce(
    Response.json(
      {
        error: msg,
        permission_denied: true,
        payout_holds: [
          {
            affiliate_id: 42,
            transfer_id: "tr_saved",
            opened_at: "2026-12-13T02:50:00Z",
            amount_cents: 1525,
          },
        ],
      },
      { status: 502 }
    )
  );
  const { result } = renderHook(useAffiliatePayouts, { wrapper });
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.error).toBe(msg);
  expect(result.current.outcomes[42].message).toContain("tr_saved");
  expect(result.current.affiliates).toEqual([]);
});

it("returns the GoAffPro permission message from transfer without requiring refresh", async () => {
  const result = await loaded();
  const msg =
    "GoAffPro API token lacks permission for affiliate payouts. Check token scopes in GoAffPro.";
  fetchWithAuth.mockResolvedValueOnce(
    Response.json(
      { error: msg, permission_denied: true, transfer_started: false },
      { status: 502 }
    )
  );
  let notice: string | undefined;
  await act(async () => {
    notice = await result.current.transfer(result.current.affiliates[0]);
  });
  expect(notice).toBe(msg);
  expect(result.current.requiresRefresh).toBe(false);
});
