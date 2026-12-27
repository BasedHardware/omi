import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import useSWR from "swr";
import { SWRProvider } from "@/components/swr-provider";

const session = vi.hoisted(() => ({ uid: null as string | null }));
vi.mock("@/components/auth-provider", () => ({
  useAuth: () => ({ user: session.uid ? { uid: session.uid } : null }),
}));

const fetchValue = vi.fn<() => Promise<string>>();
function DashboardCard() {
  const { data } = useSWR(["fixture-route", "fixture-auth-key"], fetchValue);
  return <span>{data ?? "loading"}</span>;
}

function dashboard(page = "first") {
  return (
    <SWRProvider>
      <DashboardCard key={page} />
    </SWRProvider>
  );
}

beforeEach(() => {
  localStorage.clear();
  session.uid = "one";
  fetchValue.mockReset();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("purges only the retired cache, handles a write from an old tab, and keeps responses off disk", async () => {
  const legacyKey = "omi-admin-swr-cache-v5";
  for (const version of [1, 2, 3, 4, 5]) {
    localStorage.setItem(`omi-admin-swr-cache-v${version}`, "old");
  }
  localStorage.setItem("preferences", "keep");

  const read = vi.spyOn(Storage.prototype, "getItem");
  const write = vi.spyOn(Storage.prototype, "setItem");
  fetchValue.mockResolvedValue("current");
  render(dashboard());
  expect(await screen.findByText("current")).toBeTruthy();
  expect(read).not.toHaveBeenCalled();
  expect(write).not.toHaveBeenCalled();
  expect(Object.keys(localStorage)).toEqual(["preferences"]);

  localStorage.setItem(legacyKey, "old");
  window.dispatchEvent(
    new StorageEvent("storage", { key: legacyKey, storageArea: localStorage })
  );
  expect(Object.keys(localStorage)).toEqual(["preferences"]);
});

it("deduplicates navigation for the same account and resets on account switch, sign-out and sign-in", async () => {
  fetchValue.mockResolvedValue("account one");
  const view = render(dashboard());
  expect(await screen.findByText("account one")).toBeTruthy();
  view.rerender(dashboard("second"));
  expect(screen.getByText("account one")).toBeTruthy();
  expect(fetchValue).toHaveBeenCalledTimes(1);

  for (const [uid, value] of [
    ["two", "account two"],
    [null, "signed out"],
    ["one", "new session"],
  ] as const) {
    session.uid = uid;
    fetchValue.mockResolvedValue(value);
    view.rerender(dashboard("second"));
    expect(screen.getByText("loading")).toBeTruthy();
    expect(await screen.findByText(value)).toBeTruthy();
  }
  expect(fetchValue).toHaveBeenCalledTimes(4);
});

it("isolates requests that finish after an account switch or sign-out and re-sign-in", async () => {
  let finishSwitch!: (value: string) => void;
  fetchValue.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finishSwitch = resolve;
      })
  );
  const view = render(dashboard());
  session.uid = "two";
  fetchValue.mockResolvedValue("account two");
  view.rerender(dashboard());
  expect(await screen.findByText("account two")).toBeTruthy();
  await act(async () => finishSwitch("previous session"));
  expect(screen.getByText("account two")).toBeTruthy();

  let finishPreSignOut!: (value: string) => void;
  session.uid = "one";
  fetchValue.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finishPreSignOut = resolve;
      })
  );
  view.rerender(dashboard());
  session.uid = null;
  fetchValue.mockResolvedValue("signed out");
  view.rerender(dashboard());
  expect(await screen.findByText("signed out")).toBeTruthy();

  session.uid = "one";
  fetchValue.mockResolvedValue("account one fresh");
  view.rerender(dashboard());
  expect(await screen.findByText("account one fresh")).toBeTruthy();
  await act(async () => finishPreSignOut("stale pre-sign-out"));
  expect(screen.getByText("account one fresh")).toBeTruthy();
});

it("continues fetching when the browser disables storage or blocks window.localStorage access", async () => {
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
    throw new DOMException("Storage is unavailable", "SecurityError");
  });
  fetchValue.mockResolvedValue("current");
  render(dashboard());
  expect(await screen.findByText("current")).toBeTruthy();
  cleanup();

  const descriptor = Object.getOwnPropertyDescriptor(window, "localStorage");
  Object.defineProperty(window, "localStorage", {
    configurable: true,
    get() {
      throw new DOMException("Storage access denied", "SecurityError");
    },
  });
  try {
    fetchValue.mockResolvedValue("no-storage-getter");
    render(dashboard());
    expect(await screen.findByText("no-storage-getter")).toBeTruthy();
  } finally {
    if (descriptor) {
      Object.defineProperty(window, "localStorage", descriptor);
    }
  }
});

it("configures private no-store HTTP headers on authenticated admin API prefixes without disabling public/JWKS caching", async () => {
  const nextConfig = (await import("../../next.config.js")).default as {
    headers: () => Promise<
      Array<{ source: string; headers: Array<{ key: string; value: string }> }>
    >;
  };
  const rules = await nextConfig.headers();
  const bySource = new Map(rules.map((r) => [r.source, r.headers]));

  for (const prefix of [
    "/api/omi/:path*",
    "/api/organizations/:path*",
    "/api/distributors/:path*",
    "/api/agent/:path*",
    "/api/internal/:path*",
  ]) {
    expect(bySource.get(prefix)).toContainEqual({
      key: "Cache-Control",
      value: "private, no-store",
    });
  }

  for (const rule of rules) {
    const setsNoStore = rule.headers.some(
      (h) =>
        h.key.toLowerCase() === "cache-control" &&
        h.value.toLowerCase().includes("no-store")
    );
    if (setsNoStore) {
      expect(rule.source).not.toContain("/api/public");
      expect(rule.source).not.toContain("/api/grafana/jwks");
      expect(rule.source).not.toBe("/(.*)?");
    }
  }
});
