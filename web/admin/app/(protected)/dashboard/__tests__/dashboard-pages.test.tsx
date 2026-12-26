import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { SWRConfig } from "swr";
import { afterEach, expect, it, vi } from "vitest";
import Dashboard from "../page";
import Payouts from "../payouts/page";

const fixtures = vi.hoisted(() => ({
  query: "",
  fetchPage: vi.fn(),
  uid: "owner",
  token: "synthetic",
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(fixtures.query),
}));
vi.mock("@/hooks/useAuthToken", () => ({
  useAuthToken: () => ({ token: fixtures.token }),
  authenticatedFetcher: fixtures.fetchPage,
}));
vi.mock("../classic/page", () => ({
  default: () => <h1>Classic charts</h1>,
}));

vi.mock("@/components/auth-provider", () => ({
  useAuth: () => ({ user: { uid: fixtures.uid } }),
}));

afterEach(() => {
  cleanup();
  fixtures.query = "";
  fixtures.fetchPage.mockReset();
  fixtures.uid = "owner";
  fixtures.token = "synthetic";
});

function renderBoard() {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <Dashboard />
    </SWRConfig>
  );
}

const embed = () => ({
  enabled: true,
  url: "about:blank",
  expiresAt: Date.now() + 600000,
});

it("keeps a failed dashboard login actionable and retries the same embed once", async () => {
  fixtures.fetchPage
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(embed());
  renderBoard();
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Dashboard login unavailable"
  );
  expect(
    screen
      .getByRole("link", { name: "Open analytics dashboard" })
      .getAttribute("href")
  ).toBe("/dashboard/classic");
  fireEvent.click(
    screen.getByRole("button", { name: "Retry dashboard login" })
  );
  const frame = await screen.findByTitle("Omi analytics (Grafana)");
  expect(frame.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(fixtures.fetchPage).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
    "Business overview"
  );
  expect(
    screen.getByRole("button", { name: "Refresh dashboard login" })
  ).toBeTruthy();
});

it("retains the classic dashboard fallback for users without finance access", async () => {
  fixtures.fetchPage.mockRejectedValue({ status: 403 });
  renderBoard();
  await screen.findByText("Classic charts");
  expect(screen.queryByTitle("Omi analytics (Grafana)")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("keeps the scaled TV frame free of the new page header", async () => {
  fixtures.query = "tv=0.5";
  fixtures.fetchPage.mockResolvedValue(embed());
  renderBoard();
  const frame = await screen.findByTitle("Omi analytics (Grafana)");
  expect(frame.style.transform).toBe("scale(0.5)");
  expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
});

function row(id = "po_example", amount = 1250, currency = "usd") {
  return {
    apps: [
      { id: "1", name: "Calendar", uid: "demo-user" },
      { id: "2", name: "Notes", uid: "demo-user" },
    ],
    payout: {
      id,
      amount,
      currency,
      status: "paid",
      created: 1776000000,
      arrival_date: 1776100000,
      method: "standard",
      type: "bank_account",
      automatic: true,
      livemode: false,
    },
  };
}
function page(payouts = [row()], nextCursor: string | null = null) {
  return { payouts, nextCursor, partial: false };
}
const loadMore = async () =>
  fireEvent.click(
    await screen.findByRole("button", { name: "Load More Payouts" })
  );

it("shows a shared payout once with both app labels even across overlapping pages", async () => {
  fixtures.fetchPage
    .mockResolvedValueOnce(page([row()], "opaque"))
    .mockResolvedValueOnce(page([row(), row("po_extra")]));
  render(<Payouts />);
  await screen.findByText("Payout ID: po_example");
  expect(screen.getByText("Calendar")).toBeTruthy();
  expect(screen.getByText("Notes")).toBeTruthy();
  expect(screen.getByText("bank account")).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "Status" })).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "App" })).toBeTruthy();
  await loadMore();
  await screen.findByText("Payout ID: po_extra");
  expect(screen.getAllByText("Payout ID: po_example")).toHaveLength(1);
  expect(screen.getByText("2 of 2 loaded rows")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Load More Payouts" })
  ).toBeNull();
});

it("formats native amounts in the correct Stripe currency units", async () => {
  fixtures.fetchPage.mockResolvedValueOnce(
    page([
      row(),
      row("po_yen", 1200, "jpy"),
      row("po_dinar", 12340, "kwd"),
      row("po_krona", 120000, "isk"),
      row("po_shilling", 120000, "ugx"),
    ])
  );
  render(<Payouts />);
  await screen.findByText("$12.50");
  for (const amount of ["¥1,200", "KWD 12.340", "ISK 1,200", "UGX 1,200"]) {
    expect(screen.getByText(amount)).toBeTruthy();
  }
});

it("shows healthy payouts and skipped accounts until the operator refreshes", async () => {
  fixtures.fetchPage
    .mockResolvedValueOnce({
      ...page([row()], "opaque"),
      partial: true,
      skippedAccounts: [
        {
          account: "acct_unavailable",
          apps: [{ id: "3", name: "Unavailable App" }],
        },
      ],
    })
    .mockResolvedValueOnce(page([row("po_extra")]))
    .mockResolvedValueOnce(page([row("po_recovered")]));
  render(<Payouts />);
  await screen.findByText("Payout ID: po_example");
  expect(screen.getByRole("alert").textContent).toContain("Unavailable App");
  expect(screen.getByRole("alert").textContent).toContain("acct_unavailable");
  await loadMore();
  await screen.findByText("Payout ID: po_extra");
  expect(screen.getByRole("alert").textContent).toContain(
    "1 Stripe account skipped"
  );
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await screen.findByText("Payout ID: po_recovered");
  expect(screen.queryByRole("alert")).toBeNull();
});

it.each(["partial", "offline"])(
  "preserves loaded payouts and retries the same cursor after a %s source failure",
  async (kind) => {
    fixtures.fetchPage.mockResolvedValueOnce(page([row()], "opaque"));
    if (kind === "partial")
      fixtures.fetchPage.mockResolvedValueOnce({
        ...page([row("po_incomplete")]),
        partial: true,
      });
    else fixtures.fetchPage.mockRejectedValueOnce({ status: 502 });
    fixtures.fetchPage.mockResolvedValueOnce(page([row("po_extra")]));
    render(<Payouts />);
    await loadMore();
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryByText("Payout ID: po_incomplete")).toBeNull();
    expect(screen.getByText("Payout ID: po_example")).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Load More Payouts" })
    ).toBeNull();
    fireEvent.click(retry);
    await screen.findByText("Payout ID: po_extra");
    expect(screen.getByText("2 of 2 loaded rows")).toBeTruthy();
    const next = "/api/omi/all-payouts?cursor=opaque";
    expect(fixtures.fetchPage.mock.calls.map(([key]) => key[0])).toEqual([
      "/api/omi/all-payouts",
      next,
      next,
    ]);
  }
);

it.each([403, 409])(
  "discards previous rows when pagination returns %i",
  async (status) => {
    fixtures.fetchPage
      .mockResolvedValueOnce(page([row()], "opaque"))
      .mockRejectedValueOnce({ status });
    render(<Payouts />);
    await loadMore();
    await screen.findByText(
      status === 403 ? /access is unavailable/ : /Refresh to start again/
    );
    expect(screen.queryByText("Payout ID: po_example")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByText("No Payouts Found")).toBeNull();
  }
);

it.each(["refresh", "account switch"])(
  "ignores a late payout page after %s",
  async (action) => {
    let resolve!: (response: ReturnType<typeof page>) => void;
    const late = new Promise<ReturnType<typeof page>>((done) => {
      resolve = done;
    });
    fixtures.fetchPage
      .mockResolvedValueOnce(page([row()], "opaque"))
      .mockReturnValueOnce(late)
      .mockResolvedValueOnce(page([row("po_current")]));
    const view = render(<Payouts />);
    await loadMore();
    await screen.findByText(/Loading more payouts/);
    if (action === "refresh")
      fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    else {
      fixtures.uid = "next-owner";
      view.rerender(<Payouts />);
    }
    await screen.findByText("Payout ID: po_current");
    await act(async () => {
      resolve(page([row("po_old")]));
      await late;
    });
    expect(screen.getByText("Payout ID: po_current")).toBeTruthy();
    expect(screen.queryByText("Payout ID: po_old")).toBeNull();
    expect(screen.queryByText("Payout ID: po_example")).toBeNull();
  }
);

it("retains the same reader's cursor on token renewal and waits for renewed access", async () => {
  let resolve!: (response: ReturnType<typeof page>) => void;
  const renewed = new Promise<ReturnType<typeof page>>((done) => {
    resolve = done;
  });
  fixtures.fetchPage
    .mockResolvedValueOnce(page([row()], "opaque"))
    .mockResolvedValueOnce(page([row("po_second")]))
    .mockReturnValueOnce(renewed);
  const view = render(<Payouts />);
  await loadMore();
  await screen.findByText("Payout ID: po_second");
  fixtures.token = "rotated";
  view.rerender(<Payouts />);
  expect(screen.queryByText("Payout ID: po_example")).toBeNull();
  expect(fixtures.fetchPage).toHaveBeenLastCalledWith([
    "/api/omi/all-payouts?cursor=opaque",
    "rotated",
  ]);
  await act(async () => {
    resolve(page([row("po_renewed")]));
    await renewed;
  });
  expect(screen.getByText("Payout ID: po_renewed")).toBeTruthy();
  expect(screen.getByText("Payout ID: po_example")).toBeTruthy();
  expect(screen.queryByText("Payout ID: po_second")).toBeNull();
});

it("offers retry instead of an endless spinner for a null response", async () => {
  fixtures.fetchPage.mockResolvedValueOnce(null);
  render(<Payouts />);
  await screen.findByRole("button", { name: "Retry" });
  expect(screen.queryByText("No Payouts Found")).toBeNull();
});
