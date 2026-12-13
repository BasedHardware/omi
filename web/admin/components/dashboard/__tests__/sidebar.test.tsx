import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { DashboardSidebar } from "../sidebar";
import { currentPage, sections } from "../navigation";
import { pageScope } from "@/lib/admin-access";

const state = vi.hoisted(() => ({
  path: "/dashboard/affiliates",
  scopes: ["finance:read"],
  signOut: vi.fn(),
}));
vi.mock("next/navigation", () => ({ usePathname: () => state.path }));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminAccess: () => ({ access: { scopes: state.scopes } }),
}));
vi.mock("@/components/auth-provider", () => ({
  useAuth: () => ({ signOut: state.signOut }),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  state.path = "/dashboard/affiliates";
  state.scopes = ["finance:read"];
});

it("uses the same active group for a record as for its parent, without displaying identifiers", () => {
  const pages = sections.flatMap((s) => s.items);
  expect(new Set(pages.map((p) => p.href)).size).toBe(pages.length);
  for (const item of pages) {
    expect(pageScope(item.href)).toBeTruthy();
    expect(currentPage(item.href)?.title).toBe(item.title);
  }
  expect(currentPage("/dashboard/apps/123")).toEqual({
    title: "Apps",
    section: "Product",
  });
  expect(currentPage("/dashboard/apps-old")).toBeUndefined();
});

it("filters only authorized links, clears on escape and follows scope changes", () => {
  const { rerender } = render(<DashboardSidebar />);
  const input = screen.getByRole("searchbox");
  expect(
    screen
      .getByRole("link", { name: "Affiliates" })
      .getAttribute("aria-current")
  ).toBe("page");
  expect(screen.queryByRole("link", { name: "Team" })).toBeNull();
  fireEvent.change(input, { target: { value: "  TEAM " } });
  expect(screen.getByText("No matching pages")).toBeTruthy();
  fireEvent.keyDown(input, { key: "Escape" });
  expect(screen.getByRole("link", { name: "Subscriptions" })).toBeTruthy();
  fireEvent.change(input, { target: { value: "finANCE" } });
  expect(screen.getByRole("link", { name: "Affiliates" })).toBeTruthy();
  state.scopes = ["users:read"];
  rerender(<DashboardSidebar />);
  expect(screen.queryByRole("link", { name: "Affiliates" })).toBeNull();
  fireEvent.keyDown(input, { key: "Escape" });
  expect(screen.getByRole("link", { name: "Fair Use" })).toBeTruthy();
});

it("keeps phone expansion temporary and restores the desktop setting", () => {
  let narrow = true;
  const listeners = new Set<() => void>();
  vi.stubGlobal("matchMedia", () => ({
    get matches() {
      return narrow;
    },
    addEventListener: (_: string, cb: () => void) => listeners.add(cb),
    removeEventListener: (_: string, cb: () => void) => listeners.delete(cb),
  }));
  localStorage.setItem("sidebarCollapsed", "false");
  const { rerender, unmount } = render(<DashboardSidebar />);
  const toggle = (action: string) =>
    fireEvent.click(screen.getByRole("button", { name: action + " sidebar" }));
  toggle("Expand");
  fireEvent.keyDown(screen.getByRole("searchbox"), { key: "Escape" });
  toggle("Expand");
  state.path = "/dashboard/subscriptions";
  rerender(<DashboardSidebar />);
  expect(screen.queryByRole("searchbox")).toBeNull();
  expect(localStorage.getItem("sidebarCollapsed")).toBe("false");
  act(() => {
    narrow = false;
    listeners.forEach((fn) => fn());
  });
  toggle("Collapse");
  expect(localStorage.getItem("sidebarCollapsed")).toBe("true");
  expect(
    screen
      .getByRole("link", { name: "Subscriptions" })
      .getAttribute("aria-current")
  ).toBe("page");
  unmount();
  expect(listeners.size).toBe(0);
});

it("keeps the toggle and sign out usable when browser storage is unavailable", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  render(<DashboardSidebar />);
  fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
  fireEvent.click(screen.getByRole("button", { name: "Log out" }));
  expect(state.signOut).toHaveBeenCalledOnce();
});
