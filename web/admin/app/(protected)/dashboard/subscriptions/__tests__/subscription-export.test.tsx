import React from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { SubscriptionExport } from "../subscription-export";

const state = vi.hoisted(() => ({ uid: "admin", allowed: true }));
vi.mock("@/components/auth-provider", () => ({
  useAuth: () => ({ user: { uid: state.uid }, loading: false }),
}));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminAccess: () => ({
    access: { uid: state.uid },
    can: (s: string) => s === "finance:read" && state.allowed,
  }),
}));

const page = () =>
  Response.json({
    viewer: "admin",
    has_more: false,
    next_page: null,
    subscriptions: [
      {
        id: "sub_ok",
        status: "active",
        customer: { name: "Sami" },
        created: 1,
        items: { data: [] },
      },
    ],
  });
const files: string[] = [];
beforeEach(() => {
  state.allowed = true;
  state.uid = "admin";
  files.length = 0;
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = vi.fn(() => "blob:local");
      static revokeObjectURL = vi.fn();
    }
  );
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement
  ) {
    files.push(this.download);
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}
const component = (read: () => Promise<Response>, search = "") => (
  <SubscriptionExport
    read={read}
    status="all"
    search={search}
    disabled={false}
  />
);

it("requires finance read access before offering an export", () => {
  state.allowed = false;
  render(component(vi.fn()));
  expect(screen.queryByText("Export CSV")).toBeNull();
});
it.each(["cancel", "switch", "revoke", "unmount"])(
  "drops a late page after %s",
  async (event) => {
    let resolve!: (r: Response) => void;
    const read = vi.fn(
      () =>
        new Promise<Response>((done) => {
          resolve = done;
        })
    );
    const view = render(component(read));
    click("Export CSV");
    click("Download CSV");
    expect(read).toHaveBeenCalledTimes(1);
    if (event === "cancel") click("Cancel");
    if (event === "switch") {
      state.uid = "other";
      view.rerender(component(read));
    }
    if (event === "revoke") {
      state.allowed = false;
      view.rerender(component(read));
    }
    if (event === "unmount") view.unmount();
    await act(async () => resolve(page()));
    expect(files).toEqual([]);
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  }
);
it("never starts reading on open, then permits one clean retry after an error", async () => {
  const read = vi
    .fn()
    .mockResolvedValueOnce(new Response(null, { status: 403 }))
    .mockResolvedValueOnce(page());
  render(component(read));
  click("Export CSV");
  expect(read).not.toHaveBeenCalled();
  click("Download CSV");
  expect((await screen.findByRole("alert")).textContent).toContain(
    "No file downloaded"
  );
  expect(files).toEqual([]);
  click("Download CSV");
  await waitFor(() => expect(files).toHaveLength(1));
  expect(files[0]).toMatch(/^omi-subscriptions-all-\d{4}-\d{2}-\d{2}\.csv$/);
  expect(document.querySelector("a[download]")).toBeNull();
});
it("explains an empty search without creating a file", async () => {
  render(component(async () => page(), "no-match"));
  click("Export CSV");
  click("Download CSV");
  expect((await screen.findByRole("alert")).textContent).toContain(
    "No subscriptions match"
  );
  expect(files).toEqual([]);
});
