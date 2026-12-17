// @vitest-environment node
import { NextRequest, NextResponse } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { GET } from "@/app/api/omi/all-payouts/route";

const mock = vi.hoisted(() => ({
  guard: vi.fn(),
  list: vi.fn(),
  query: vi.fn(),
  users: vi.fn(),
  read: vi.fn(),
}));
vi.mock("@/lib/auth", () => ({ requireScope: mock.guard }));
vi.mock("@/lib/stripe", () => ({ getStripeRead: mock.read }));
vi.mock("@/lib/firebase/admin", () => ({
  getDb: () => ({
    collection: (name: string) =>
      name === "plugins_data"
        ? {
            where: (field: string, op: string, paid: boolean) => ({
              select: () => ({ get: () => mock.query(field, op, paid) }),
            }),
          }
        : { doc: (uid: string) => uid },
    getAll: mock.users,
  }),
}));

type Row = { id: string; created: number };
type Params = {
  limit: number;
  starting_after?: string;
  created?: { lt?: number; lte?: number };
};
const data: Record<string, Row[]> = {};
let active = 0;
let highWater = 0;
const broken = new Set<string>();
let perCall = Infinity;
function seed(
  accounts: Record<string, Row[]>,
  owners: Record<string, string> = {}
) {
  Object.assign(data, accounts);
  const access = Object.keys(owners).length
    ? owners
    : Object.fromEntries(Object.keys(accounts).map((id) => [id, id]));
  mock.query.mockResolvedValue({
    docs: Object.keys(access)
      .reverse()
      .map((uid, i) => ({
        id: "app" + i,
        data: () => ({ uid, name: "App " + uid }),
      })),
  });
  mock.users.mockImplementation(async (...args: string[]) =>
    args.slice(0, -1).map((uid) => ({
      id: uid,
      data: () => ({ stripe_account_id: access[uid] }),
    }))
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  active = highWater = 0;
  broken.clear();
  perCall = Infinity;
  mock.guard.mockResolvedValue({ uid: "agent", json: NextResponse.json });
  mock.read.mockReturnValue({ payouts: { list: mock.list } });
  mock.list.mockImplementation(
    async (params: Params, { stripeAccount }: { stripeAccount: string }) => {
      highWater = Math.max(highWater, ++active);
      await Promise.resolve();
      active--;
      if (broken.has(stripeAccount)) throw new Error("provider unavailable");
      let rows = data[stripeAccount];
      if (params.starting_after) {
        const anchor = rows.findIndex(
          (row) => row.id === params.starting_after
        );
        if (anchor < 0) throw new Error("foreign cursor");
        rows = rows.slice(anchor + 1);
      }
      if (params.created?.lt !== undefined)
        rows = rows.filter((p) => p.created < params.created!.lt!);
      if (params.created?.lte !== undefined)
        rows = rows.filter((p) => p.created <= params.created!.lte!);
      const limit = Math.min(params.limit, perCall);
      return { data: rows.slice(0, limit), has_more: rows.length > limit };
    }
  );
});
const call = (query = "") =>
  GET(new NextRequest("http://localhost/api/omi/all-payouts?" + query));
const page = async (query = "") => {
  const response = await call(query);
  expect(response.status).toBe(200);
  expect(response.headers.get("cache-control")).toBe("private, no-store");
  return response.json();
};
const ids = (response: { payouts: { payout: Row }[] }) =>
  response.payouts.map((entry) => entry.payout.id);
const row = (id: string, created: number) => ({ id: "po_" + id, created });

describe("App payouts", () => {
  it("checks finance access before discovery and provider reads", async () => {
    mock.guard.mockResolvedValue(
      NextResponse.json({ error: "Forbidden" }, { status: 403 })
    );
    expect((await call()).status).toBe(403);
    expect(mock.guard).toHaveBeenCalledWith(expect.anything(), "finance:read");
    expect(mock.query).not.toHaveBeenCalled();
    expect(mock.read).not.toHaveBeenCalled();
  });

  it.each([
    "limit=0",
    "limit=-1",
    "limit=1.2",
    "limit=101",
    "limit=1&limit=2",
    "cursor=bad",
    "cursor=",
    "starting_after=po_old",
  ])("rejects invalid request %s", async (query) => {
    expect((await call(query)).status).toBe(400);
    expect(mock.query).not.toHaveBeenCalled();
  });

  it("groups owners and all paid apps sharing one account and returns only display fields", async () => {
    seed(
      {
        acct_a: [
          {
            ...row("one", 100),
            ...{ metadata: { internal: "private" }, destination: "not needed" },
          },
        ],
      },
      { a: "acct_a", b: "acct_a", c: "" }
    );
    const apps = (await mock.query()).docs;
    mock.query.mockClear();
    apps.push({ id: "fourth", data: () => ({ uid: "a", name: "Second app" }) });
    const result = await page();
    expect(mock.query).toHaveBeenCalledWith("is_paid", "==", true);
    expect(mock.list).toHaveBeenCalledTimes(1);
    expect(mock.users).toHaveBeenCalledWith("a", "b", "c", {
      fieldMask: ["stripe_account_id"],
    });
    expect(ids(result)).toEqual(["po_one"]);
    expect(result.payouts[0].apps.map((a: { id: string }) => a.id)).toEqual([
      "app1",
      "app2",
      "fourth",
    ]);
    expect(result.payouts[0].payout).toEqual(row("one", 100));
    expect(JSON.stringify(result)).not.toContain("acct_a");
    expect(result.nextCursor).toBeNull();
  });

  it.each([1, 2, 3, 4, 5, 9, 100])(
    "merges tied seconds in native order across page boundaries at limit %i",
    async (limit) => {
      seed({
        acct_c: [row("c1", 100), row("c2", 100), row("c3", 80)],
        acct_a: [row("z", 101), row("y", 100), row("a", 100), row("b", 80)],
        acct_b: [row("d", 105), row("e", 100), row("f", 90)],
        empty: [],
      });
      const all: string[] = [];
      let cursor: string | null = null;
      let pages = 0;
      do {
        const result = await page(
          "limit=" + limit + (cursor ? "&cursor=" + cursor : "")
        );
        expect(result.partial).toBe(false);
        expect(result.payouts.length).toBeLessThanOrEqual(limit);
        all.push(...ids(result));
        cursor = result.nextCursor;
        expect(++pages).toBeLessThanOrEqual(10);
      } while (cursor);
      expect(all).toEqual([
        "po_d",
        "po_z",
        "po_y",
        "po_a",
        "po_e",
        "po_c1",
        "po_c2",
        "po_f",
        "po_b",
        "po_c3",
      ]);
      expect(mock.list).toHaveBeenCalledTimes(pages * 4);
    }
  );

  it("does not cross a short provider page with more results", async () => {
    perCall = 1;
    seed({ a: [row("a", 200), row("b", 100)], b: [row("c", 90)] });
    const first = await page();
    expect(ids(first)).toEqual(["po_a"]);
    const second = await page("cursor=" + first.nextCursor);
    expect(ids(second)).toEqual(["po_b", "po_c"]);
    expect(second.nextCursor).toBeNull();
  });

  it("paginates healthy accounts across ties as the skipped sources change", async () => {
    seed({
      acct_a: [row("a1", 100), row("a2", 100)],
      acct_b: [row("b", 200)],
      acct_c: [row("c1", 100), row("c2", 90)],
      acct_d: [row("d", 80)],
    });
    broken.add("acct_b");
    const first = await page("limit=1");
    expect(ids(first)).toEqual(["po_a1"]);
    expect(first).toMatchObject({
      partial: true,
      failedAccounts: 1,
      skippedAccounts: [
        { account: "acct_b", apps: [{ id: "app2", name: "App acct_b" }] },
      ],
    });
    expect(first.skippedAccounts[0].apps[0]).not.toHaveProperty("uid");
    expect(first).not.toHaveProperty("error");

    broken.add("acct_d");
    const second = await page("limit=2&cursor=" + first.nextCursor);
    expect(ids(second)).toEqual(["po_a2", "po_c1"]);
    expect(second.failedAccounts).toBe(2);
    expect(
      second.skippedAccounts.map(({ account }: { account: string }) => account)
    ).toEqual(["acct_b", "acct_d"]);

    broken.delete("acct_d");
    const third = await page("limit=2&cursor=" + second.nextCursor);
    expect(ids(third)).toEqual(["po_c2", "po_d"]);
    expect(third.nextCursor).toBeNull();
  });

  it("returns a usable empty page when the only readable account has no payouts", async () => {
    seed({ a: [row("a", 200)], b: [] });
    broken.add("a");
    expect(await page()).toMatchObject({
      partial: true,
      payouts: [],
      nextCursor: null,
      failedAccounts: 1,
    });
  });

  it("allows retrying the same cursor after a total source failure", async () => {
    seed({ a: [row("a", 200), row("b", 100)], b: [row("c", 90)] });
    const first = await page("limit=1");
    const resume = "cursor=" + first.nextCursor;
    broken.add("a");
    broken.add("b");
    const failed = await call(resume);
    expect(failed.status).toBe(502);
    expect(await failed.json()).toMatchObject({
      partial: false,
      failedAccounts: 2,
      nextCursor: null,
    });
    broken.clear();
    expect(ids(await page(resume))).toEqual(["po_b", "po_c"]);
  });

  it("requires refresh before resuming a changed account roster", async () => {
    seed({ a: [row("a", 1), row("b", 1)] });
    const first = await page("limit=1");
    seed({ z: [row("z", 3)] });
    expect((await call("cursor=" + first.nextCursor)).status).toBe(409);
    expect(mock.list).toHaveBeenCalledTimes(1);
  });

  it("reads in bounded batches and treats an empty source distinctly from unavailable discovery", async () => {
    seed(
      Object.fromEntries(
        Array.from({ length: 103 }, (_, i) => ["acct_" + i, []])
      )
    );
    expect(await page()).toEqual({
      payouts: [],
      nextCursor: null,
      partial: false,
    });
    expect(mock.list).toHaveBeenCalledTimes(103);
    expect(highWater).toBe(4);
    expect(mock.users).toHaveBeenCalledTimes(2);
    mock.users.mockRejectedValue(new Error("offline"));
    expect((await call()).status).toBe(502);
    expect(mock.list).toHaveBeenCalledTimes(103);
  });
});
