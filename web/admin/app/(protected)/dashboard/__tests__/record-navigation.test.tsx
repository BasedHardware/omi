import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import FairUsePage from "../fair-use/page";
import FeedbackPage from "../feedback/page";
import SubscriptionsPage from "../subscriptions/page";

const fetchWithAuth = vi.hoisted(() =>
  vi.fn<(url: string, init?: RequestInit) => Promise<Response>>()
);
const auth = vi.hoisted(() => ({ token: "test" }));
vi.mock("@/hooks/useAuthToken", () => ({
  useAuthFetch: () => ({ token: auth.token, fetchWithAuth }),
  authenticatedFetcher: async ([url]: [string, string]) =>
    (await fetchWithAuth(url)).json(),
}));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminAccess: () => ({ access: { uid: "admin" }, can: () => true }),
}));

afterEach(() => {
  cleanup();
  auth.token = "test";
  fetchWithAuth.mockReset();
  vi.restoreAllMocks();
});

function delayed() {
  let resolve!: (value: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return {
    promise,
    deliver: async (response: Response) =>
      act(async () => {
        resolve(response);
        await promise;
      }),
  };
}

const button = (name: string) =>
  screen.getByRole("button", { name }) as HTMLButtonElement;
const click = (name: string) => fireEvent.click(button(name));
const detail = (uid: string) =>
  Response.json({
    uid,
    profile: { name: "User " + uid },
    events: [{ id: "event" }],
    state: { stage: "warning" },
  });
const list = () =>
  Response.json({
    users: ["A", "B"].map((uid) => ({ uid, stage: "warning" })),
  });
const lookup = (query: string) => {
  const input = screen.getByPlaceholderText(/or user UID/);
  fireEvent.change(input, { target: { value: query } });
  fireEvent.keyDown(input, { key: "Enter" });
};

it("a slow case lookup cannot start a second detail request over a direct selection", async () => {
  const first = delayed();
  fetchWithAuth.mockImplementation(async (url) =>
    url.includes("/flagged")
      ? list()
      : url.includes("/case/")
      ? first.promise
      : detail(url.endsWith("/B") ? "B" : "A")
  );
  render(<FairUsePage />);
  lookup("FU-001");
  lookup("B");
  await screen.findByText("User B");
  await first.deliver(Response.json({ uid: "A" }));
  expect(screen.getByText("User B")).toBeTruthy();
  expect(
    fetchWithAuth.mock.calls.some(([url]) => url.endsWith("/user/A"))
  ).toBe(false);
});

it("a delayed row cannot replace a newer detail or reopen it after Back", async () => {
  const first = delayed();
  fetchWithAuth.mockImplementation(async (url) =>
    url.includes("/flagged")
      ? list()
      : url.endsWith("/A")
      ? first.promise
      : detail("B")
  );
  render(<FairUsePage />);
  const views = await screen.findAllByRole("button", { name: "View" });
  fireEvent.click(views[0]);
  fireEvent.click(views[1]);
  await screen.findByText("User B");
  click("Back");
  await first.deliver(detail("A"));
  expect(screen.getByText("Fair Use Admin")).toBeTruthy();
});

it.each([
  ["Reset to Clean", "reset"],
  ["Set Restrict", "set-stage"],
  ["Resolve", "resolve-event"],
])("Back during %s leaves the next user selected", async (label, path) => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const post = delayed();
  fetchWithAuth.mockImplementation(async (url, init) =>
    init?.method === "POST"
      ? post.promise
      : url.includes("/flagged")
      ? list()
      : detail(url.endsWith("/A") ? "A" : "B")
  );
  render(<FairUsePage />);
  lookup("A");
  await screen.findByText("User A");
  click(label);
  expect(fetchWithAuth.mock.calls.at(-1)?.[0]).toContain("/user/A/" + path);
  click("Back");
  lookup("B");
  await screen.findByText("User B");
  await post.deliver(Response.json({ success: true }));
  expect(screen.getByText("User B")).toBeTruthy();
  expect(
    fetchWithAuth.mock.calls.filter(([url]) => url.endsWith("/user/A"))
  ).toHaveLength(1);
});

it("ignores the previous user's late reload after a confirmed action", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const reload = delayed();
  let reads = 0;
  fetchWithAuth.mockImplementation(async (url, init) => {
    if (init?.method === "POST") return Response.json({ success: true });
    if (url.includes("/flagged")) return list();
    if (url.endsWith("/B")) return detail("B");
    return ++reads === 1 ? detail("A") : reload.promise;
  });
  render(<FairUsePage />);
  lookup("A");
  await screen.findByText("User A");
  click("Reset to Clean");
  await waitFor(() => expect(reads).toBe(2));
  click("Back");
  lookup("B");
  await screen.findByText("User B");
  await reload.deliver(detail("A"));
  expect(screen.getByText("User B")).toBeTruthy();
});

it("late filter failures do not overwrite newer results", async () => {
  const slow = delayed();
  fetchWithAuth.mockImplementation(async (url) =>
    url.endsWith("stage=warning") ? slow.promise : list()
  );
  render(<FairUsePage />);
  click("Warning");
  click("Restrict");
  await screen.findAllByRole("button", { name: "View" });
  await slow.deliver(Response.json({}, { status: 500 }));
  expect(screen.queryByText(/Failed/)).toBeNull();
});

function report(url: string, count = 4) {
  return Response.json({
    date: url.split("/").at(-1),
    generated_at: "2026-12-11",
    total_negative: count,
    counts_by_surface: {},
    counts_by_reason: {},
    counts_by_platform: {},
    entries: [],
  });
}

it.each([200, 500])(
  "regeneration finishing with %i cannot reload or report an error on a different day",
  async (status) => {
    const post = delayed();
    fetchWithAuth.mockImplementation(async (url, init) =>
      init?.method === "POST" ? post.promise : report(url)
    );
    const { container } = render(<FeedbackPage />);
    await screen.findByText(/4 thumbs-down/);
    click("Regenerate");
    fireEvent.change(container.querySelector("input")!, {
      target: { value: "2022-05-08" },
    });
    await screen.findByText("4 thumbs-down on 2022-05-08");
    await post.deliver(Response.json({ error: "old failure" }, { status }));
    expect(screen.getByText("4 thumbs-down on 2022-05-08")).toBeTruthy();
    expect(screen.queryByText("old failure")).toBeNull();
    expect(fetchWithAuth).toHaveBeenCalledTimes(3);
    expect(button("Regenerate").disabled).toBe(false);
  }
);

it.each(["return", "renew token", "return after failure"])(
  "waits for the selected day's pending regeneration on %s",
  async (scenario) => {
    const post = delayed();
    let regenerated = false;
    fetchWithAuth.mockImplementation(async (url, init) =>
      init?.method === "POST" ? post.promise : report(url, regenerated ? 7 : 4)
    );
    const { rerender } = render(<FeedbackPage />);
    await screen.findByText(/4 thumbs-down/);
    const date = screen.getByLabelText("UTC report date") as HTMLInputElement;
    const original = date.value;
    click("Regenerate");
    if (scenario === "renew token") {
      auth.token = "new token";
      rerender(<FeedbackPage />);
    } else {
      fireEvent.change(date, { target: { value: "2020-12-01" } });
      await screen.findByText("4 thumbs-down on 2020-12-01");
      fireEvent.change(date, { target: { value: original } });
    }
    expect(button("Generating…").disabled).toBe(true);
    expect(button("Reload").disabled).toBe(true);
    expect(fetchWithAuth).toHaveBeenCalledTimes(
      scenario === "renew token" ? 2 : 3
    );
    if (scenario === "return after failure") {
      await post.deliver(
        Response.json({ error: "Generation failed" }, { status: 500 })
      );
      expect((await screen.findByRole("alert")).textContent).toContain(
        "Generation failed"
      );
      expect(button("Regenerate").disabled).toBe(false);
      click("Reload");
      await screen.findByText("4 thumbs-down on " + original);
    } else {
      regenerated = true;
      await post.deliver(Response.json({}));
      await screen.findByText("7 thumbs-down on " + original);
    }
    const requests = fetchWithAuth.mock.calls.filter(([url]) =>
      url.endsWith(original)
    );
    expect(requests.map(([, init]) => init?.method ?? "GET")).toEqual([
      "GET",
      "POST",
      "GET",
    ]);
  }
);

function page(id: string, next: string | null, status = "active") {
  return Response.json({
    subscriptions: [
      {
        id,
        customer: { email: id + "@example.test" },
        items: { data: [] },
        status,
        created: 1,
      },
    ],
    has_more: !!next,
    has_previous: false,
    next_page: next,
    previous_page: id,
  });
}
function subscriptionApi(
  read: (params: URLSearchParams) => Response | Promise<Response>
) {
  fetchWithAuth.mockImplementation(async (url) =>
    url.includes("/stats/")
      ? Response.json({ mrr: 100, arr: 1200, monthly: 4, annual: 3, data: [] })
      : read(new URL(url, "http://localhost").searchParams)
  );
}

it("moves back from a final subscriptions page using the same filtered forward cursors", async () => {
  const history: string[] = [];
  subscriptionApi((params) => {
    if (!params.has("status")) return page("all", null);
    const cursor = params.get("starting_after") ?? "first";
    history.push(cursor);
    return cursor === "first"
      ? page("one", "one")
      : cursor === "one"
      ? page("two", "two")
      : page("three", null);
  });
  render(<SubscriptionsPage />);
  await screen.findByText("all");
  fireEvent.change(screen.getByRole("combobox"), {
    target: { value: "active" },
  });
  await screen.findByText("one");
  click("Next");
  await screen.findByText("two");
  click("Next");
  await screen.findByText("three");
  click("Previous");
  await screen.findByText("two");
  click("Previous");
  await screen.findByText("one");
  expect(button("Previous").disabled).toBe(true);
  expect(history).toEqual(["first", "one", "two", "one", "first"]);
});

it("retries the failed cursor, clears its error and preserves Previous", async () => {
  let attempts = 0;
  subscriptionApi((params) =>
    !params.has("starting_after")
      ? page("one", "one")
      : ++attempts === 1
      ? Response.json({}, { status: 503 })
      : page("two", null)
  );
  render(<SubscriptionsPage />);
  await screen.findByText("one");
  click("Next");
  await screen.findByText("Retry");
  click("Retry");
  await screen.findByText("two");
  expect(screen.queryByText("Retry")).toBeNull();
  expect(button("Previous").disabled).toBe(false);
});

it("changing status abandons a pending cursor and clears navigation history", async () => {
  const oldPage = delayed();
  subscriptionApi((params) =>
    params.has("starting_after")
      ? oldPage.promise
      : params.has("status")
      ? page("current", null, "canceled")
      : page("one", "one")
  );
  render(<SubscriptionsPage />);
  await screen.findByText("one");
  click("Next");
  fireEvent.change(screen.getByRole("combobox"), {
    target: { value: "canceled" },
  });
  await screen.findByText("current");
  await oldPage.deliver(page("old", null));
  expect(screen.getByText("current")).toBeTruthy();
  expect(screen.queryByText("Previous")).toBeNull();
});

it("reopening the same UID waits for its pending reset before reading again", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const post = delayed();
  let reads = 0;
  fetchWithAuth.mockImplementation(async (url, init) => {
    if (init?.method === "POST") return post.promise;
    if (url.includes("/flagged")) return list();
    return ++reads === 1
      ? detail("A")
      : Response.json({
          uid: "A",
          profile: { name: "Updated A" },
          events: [],
          state: { stage: "none" },
        });
  });
  render(<FairUsePage />);
  lookup("A");
  await screen.findByText("User A");
  click("Reset to Clean");
  click("Back");
  lookup("A");
  expect(reads).toBe(1);
  await post.deliver(Response.json({ success: true }));
  expect(await screen.findByText("Updated A")).toBeTruthy();
  expect(reads).toBe(2);
});

it("a failed read after a successful reset retires the stale controls", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  let reads = 0;
  fetchWithAuth.mockImplementation(async (url, init) => {
    if (init?.method === "POST") return Response.json({ success: true });
    if (url.includes("/flagged")) return list();
    return ++reads === 1 ? detail("A") : Response.json({}, { status: 500 });
  });
  render(<FairUsePage />);
  lookup("A");
  await screen.findByText("User A");
  click("Reset to Clean");
  await screen.findByText(/Change saved/);
  expect(screen.queryByText("Reset to Clean")).toBeNull();
  expect(screen.getByText("Fair Use Admin")).toBeTruthy();
});

it("retries a missing report with one POST then one GET for the selected day", async () => {
  let available = false;
  fetchWithAuth.mockImplementation(async (url, init) => {
    if (init?.method === "POST") {
      available = true;
      return Response.json({});
    }
    return available ? report(url) : Response.json({}, { status: 404 });
  });
  render(<FeedbackPage />);
  await screen.findByText(/No report for/);
  click("Regenerate");
  await screen.findByText(/4 thumbs-down on/);
  const calls = fetchWithAuth.mock.calls;
  expect(calls.map(([url]) => url)).toEqual(Array(3).fill(calls[0][0]));
  expect(calls.map(([, init]) => init?.method ?? "GET")).toEqual([
    "GET",
    "POST",
    "GET",
  ]);
});

it("retains fresh subscriptions metrics when the previous refresh completes late", async () => {
  const oldRevenue = delayed();
  let revenueReads = 0;
  fetchWithAuth.mockImplementation(async (url) => {
    if (url.endsWith("/revenue"))
      return ++revenueReads === 1
        ? oldRevenue.promise
        : Response.json({ mrr: 125, arr: 1500 });
    if (url.includes("/stats/"))
      return Response.json({ monthly: 0, annual: 2, data: [] });
    return page("current", null);
  });
  render(<SubscriptionsPage />);
  await screen.findByText("current");
  click("Refresh");
  await screen.findByText("$125");
  await oldRevenue.deliver(
    Response.json({ mrr: 0, arr: 0, unavailable: true })
  );
  expect(screen.getByText("$125")).toBeTruthy();
  expect(screen.queryByText(/Some metrics failed/)).toBeNull();
});

it("keeps a mismatched report out of the selected day", async () => {
  fetchWithAuth.mockImplementation(async () => report("/reports/2000-01-01"));
  render(<FeedbackPage />);
  expect(await screen.findByText(/Report date does not match/)).toBeTruthy();
  expect(screen.queryByText(/thumbs-down on 2000-01-01/)).toBeNull();
});

it("distinguishes a known zero from an unavailable revenue source", async () => {
  fetchWithAuth.mockImplementation(async (url) => {
    if (url.endsWith("/revenue"))
      return Response.json({ mrr: 0, arr: 0, unavailable: true });
    if (url.includes("/stats/"))
      return Response.json({ monthly: 0, annual: 2, data: [] });
    return page("current", null);
  });
  render(<SubscriptionsPage />);
  await screen.findByText("current");
  expect(await screen.findByText(/Some metrics failed/)).toBeTruthy();
  expect(screen.queryByText("$0")).toBeNull();
  expect(screen.getByText("0")).toBeTruthy();
  expect(screen.getAllByText("N/A")).toHaveLength(3);
});
