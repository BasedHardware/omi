import { createElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

const state = vi.hoisted(() => ({
  fetch: vi.fn(),
  mutate: vi.fn(),
  toast: vi.fn(),
  apps: [] as unknown[],
}));
vi.mock("swr", () => ({ mutate: state.mutate, default: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({}) }));
vi.mock("@/components/auth-provider", () => ({
  useAuth: () => ({ user: { uid: "u" } }),
}));
vi.mock("@/hooks/useAuthToken", () => ({
  useAuthFetch: () => ({ fetchWithAuth: state.fetch, token: "t" }),
}));
vi.mock("@/hooks/use-toast", () => ({
  useToast: () => ({ toast: state.toast }),
}));
vi.mock("@/hooks/useApps", () => ({
  useApps: () => ({ apps: state.apps, isLoading: false, error: null }),
}));
vi.mock("@/components/dashboard/edit-app-drawer", () => ({
  default: () => null,
}));

import { AppsList } from "@/components/dashboard/apps-list";
import { PopularApps } from "@/components/dashboard/popular-apps";

const APP = { id: "app1", name: "App", author: "Ann", capabilities: [] };
const renderList = (props: object) =>
  render(
    createElement(AppsList, {
      apps: [APP] as any,
      selectedAppIds: new Set<string>(),
      onSelectedAppIdsChange: () => {},
      ...props,
    })
  );
const openMenu = async () => {
  fireEvent.keyDown(screen.getByRole("button", { name: "Actions" }), {
    key: "Enter",
  });
  await screen.findByRole("menuitem", { name: "Edit" });
};

beforeEach(() => {
  state.fetch.mockReset();
  state.mutate.mockReset();
  state.toast.mockReset();
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(console, "log").mockImplementation(() => {});
});
afterEach(cleanup);

describe("AppsList", () => {
  it("refreshes the cached app lists after a review", async () => {
    state.fetch.mockResolvedValue({ ok: true, json: async () => ({}) });
    renderList({ showActions: true });
    fireEvent.click(screen.getByTitle("Approve"));
    await waitFor(() => expect(state.mutate).toHaveBeenCalledTimes(2));

    const matches = (key: unknown) =>
      state.mutate.mock.calls.some(
        ([filter]) => typeof filter === "function" && filter(key)
      );
    expect(matches(["/api/omi/apps", "any-token"])).toBe(true);
    expect(matches(["/api/omi/apps/unapproved", "any-token"])).toBe(true);
    expect(matches(["/api/omi/apps/stats", "any-token"])).toBe(false);
  });

  it("says when a review was refused", async () => {
    state.fetch.mockResolvedValue({
      ok: false,
      json: async () => ({ error: "Not allowed" }),
    });
    renderList({ showActions: true });
    fireEvent.click(screen.getByTitle("Reject"));
    await waitFor(() =>
      expect(state.toast).toHaveBeenCalledWith(
        expect.objectContaining({ description: "Not allowed" })
      )
    );
  });

  it("offers only menu items that do something", async () => {
    renderList({});
    await openMenu();
    expect(screen.queryByRole("menuitem", { name: "Delete" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "View Details" })).toBeNull();
    cleanup();

    const onViewDetails = vi.fn();
    renderList({ onViewDetails });
    await openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "View Details" }));
    expect(onViewDetails).toHaveBeenCalledWith("app1", "App");
  });
});

describe("PopularApps", () => {
  it("still offers to add an app when none is popular", () => {
    state.apps = [];
    render(createElement(PopularApps));
    expect(screen.getByText("No popular apps found.")).toBeTruthy();
    expect(screen.getByText("Add Popular App")).toBeTruthy();
  });
});
