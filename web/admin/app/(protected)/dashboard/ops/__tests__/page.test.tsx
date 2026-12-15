import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { OpsJob } from "@/lib/ops-jobs";
import OpsJobsPage from "../page";

vi.mock("@/hooks/useAuthToken", () => ({
  useAuthToken: () => ({ token: "test-token" }),
  useAuthFetch: () => ({ fetchWithAuth: vi.fn() }),
  authenticatedFetcher: vi.fn(),
}));

vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminAccess: () => ({ can: () => false }),
}));

vi.mock("swr", () => ({
  default: () => ({ data: { jobs, machines: [] }, mutate: vi.fn() }),
}));

function job(name: string, overrides: Partial<OpsJob> = {}): OpsJob {
  return {
    id: name,
    name,
    machine: "test-machine",
    runner: null,
    owner: null,
    schedule: null,
    description: null,
    enabled: true,
    last_run_at: null,
    last_status: null,
    last_duration_ms: null,
    last_summary: null,
    last_error_at: null,
    last_error_summary: null,
    runs_total: 0,
    errors_total: 0,
    ...overrides,
  };
}

const jobs = [
  job("Periodic job", { schedule: "*/15 * * * *" }),
  job("Daemon"),
  job("Disabled daemon", { enabled: false }),
  job("Daemon with an error", { last_status: "error" }),
];

it("counts and filters only scheduled jobs without run status as Not reporting", () => {
  render(<OpsJobsPage />);

  expect(
    within(screen.getByRole("row", { name: /Periodic job/ })).getByText(
      "Not reporting"
    )
  ).toBeTruthy();
  expect(
    within(screen.getByRole("row", { name: /Always-on/ })).getByText("Daemon")
  ).toBeTruthy();
  expect(
    within(screen.getByRole("row", { name: /Disabled daemon/ })).getByText(
      "Off"
    )
  ).toBeTruthy();
  expect(
    within(screen.getByRole("row", { name: /Daemon with an error/ })).getByText(
      "Error"
    )
  ).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: /^Not reporting\s*1$/ }));

  const jobRows = screen.getAllByRole("row").slice(1);
  expect(jobRows).toEqual([screen.getByRole("row", { name: /Periodic job/ })]);
});
