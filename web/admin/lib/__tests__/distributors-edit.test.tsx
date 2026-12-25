import { createElement } from "react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

const state = vi.hoisted(() => ({
  updateDistributor: vi.fn(async (_data: Record<string, unknown>) => ({})),
}));
vi.mock("@/hooks/useDistributors", () => ({
  useDistributors: () => ({
    distributors: [
      {
        id: "d1",
        name: "Dist",
        email: "d@example.com",
        isActive: true,
        isAdmin: false,
        countries: [],
        locationId: "loc-old",
        locationName: "Old warehouse",
      },
    ],
    // Shopify's list failed to load, or no longer has the warehouse.
    locations: [],
    loading: false,
    error: null,
    createDistributor: vi.fn(),
    updateDistributor: state.updateDistributor,
  }),
}));
vi.mock("@/hooks/use-toast", () => ({ useToast: () => ({ toast: vi.fn() }) }));

import DistributorsPage from "@/app/(protected)/dashboard/distributors/page";

beforeAll(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  );
});
afterEach(cleanup);

it("keeps the stored warehouse when it is not in the loaded list", async () => {
  render(createElement(DistributorsPage));
  fireEvent.click(screen.getByRole("button", { name: "Edit" }));
  const submit = await screen.findByRole("button", {
    name: "Update Distributor",
  });
  expect(screen.getByRole("combobox").textContent).toContain("Old warehouse");
  fireEvent.click(submit);
  await waitFor(() => expect(state.updateDistributor).toHaveBeenCalled());
  expect(state.updateDistributor.mock.calls[0][0]).toMatchObject({
    id: "d1",
    locationId: "loc-old",
    locationName: "Old warehouse",
  });
});
