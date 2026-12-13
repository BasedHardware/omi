import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { SWRConfig } from "swr";
import { afterEach, expect, it, vi } from "vitest";
import Dashboard from "../page";
import Payouts from "../payouts/page";

const fixtures = vi.hoisted(() => ({
  query: "",
  fetchEmbed: vi.fn(),
  more: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(fixtures.query),
}));
vi.mock("@/hooks/useAuthToken", () => ({
  useAuthToken: () => ({ token: "synthetic" }),
  authenticatedFetcher: fixtures.fetchEmbed,
}));
vi.mock("../classic/page", () => ({
  default: () => <h1>Classic charts</h1>,
}));

vi.mock("@/hooks/useAllPayouts", () => ({
  useAllPayouts: () => ({
    loading: false,
    hasMore: true,
    loadMorePayouts: fixtures.more,
    payouts: ["Calendar", "Notes"].map((appName) => ({
      uid: "demo-user",
      appName,
      payout: {
        id: "po_example",
        amount: 1250,
        status: "paid",
        currency: "usd",
        created: 1776000000,
        arrival_date: 1776100000,
      },
    })),
  }),
}));

afterEach(() => {
  cleanup();
  fixtures.query = "";
  fixtures.fetchEmbed.mockReset();
  fixtures.more.mockReset();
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
  fixtures.fetchEmbed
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
  expect(fixtures.fetchEmbed).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
    "Business overview"
  );
  expect(
    screen.getByRole("button", { name: "Refresh dashboard login" })
  ).toBeTruthy();
});

it("retains the classic dashboard fallback for users without finance access", async () => {
  fixtures.fetchEmbed.mockRejectedValue({ status: 403 });
  renderBoard();
  await screen.findByText("Classic charts");
  expect(screen.queryByTitle("Omi analytics (Grafana)")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("keeps the scaled TV frame free of the new page header", async () => {
  fixtures.query = "tv=0.5";
  fixtures.fetchEmbed.mockResolvedValue(embed());
  renderBoard();
  const frame = await screen.findByTitle("Omi analytics (Grafana)");
  expect(frame.style.transform).toBe("scale(0.5)");
  expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
});

it("shows repeated account payouts as app rows without inflating a lifetime total", () => {
  render(<Payouts />);
  expect(screen.getAllByText("Payout ID: po_example")).toHaveLength(2);
  expect(screen.getByText("2 of 2 loaded rows")).toBeTruthy();
  expect(screen.queryByText("$25.00")).toBeNull();
  expect(screen.getByRole("combobox", { name: "Status" })).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "App" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Load More Payouts" }));
  expect(fixtures.more).toHaveBeenCalledTimes(1);
});
