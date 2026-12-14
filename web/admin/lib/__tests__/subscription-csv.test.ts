// @vitest-environment node
import { expect, it, vi } from "vitest";
import { subscriptionCsv } from "../subscription-csv";

const item = {
  id: "si_item",
  quantity: 3,
  current_period_start: 1,
  current_period_end: 2,
  price: {
    id: "price_test",
    currency: "jpy",
    unit_amount: 500,
    recurring: { interval: "month", interval_count: 3 },
  },
};
const row = (id: string, name: string | null = "Maya") => ({
  id,
  customer: { email: "user@example.test", name, id: "customer_only" },
  metadata: { key: "never_in_csv" },
  status: "active",
  created: 1,
  items: { data: [item] },
});
const page = (id: string, more = false) => ({
  subscriptions: [row(id)],
  viewer: "admin",
  has_more: more,
  next_page: more ? id : null,
});
const options = {
  status: "all",
  search: "",
  viewer: "admin",
  current: () => true,
  progress: () => {},
};

it("starts at page one, carries the selected status, searches every page and emits one row per price", async () => {
  const read = vi
    .fn()
    .mockResolvedValueOnce(Response.json(page("first", true)))
    .mockResolvedValueOnce(
      Response.json({
        ...page("second"),
        subscriptions: [
          {
            ...row("second", 'Zoë, "Finance"\nTeam'),
            items: {
              data: [
                item,
                {
                  ...item,
                  id: "si_other",
                  quantity: null,
                  price: {
                    ...item.price,
                    unit_amount: null,
                    unit_amount_decimal: "0.025",
                    currency: "usd",
                  },
                },
              ],
            },
          },
        ],
      })
    );
  const progress = vi.fn();
  const result = await subscriptionCsv({
    ...options,
    status: "active",
    search: " ZOË ",
    read,
    progress,
  });
  expect(read.mock.calls.map((x) => x[0])).toEqual([
    "/api/omi/subscriptions?status=active&limit=100",
    "/api/omi/subscriptions?status=active&limit=100&starting_after=first",
  ]);
  expect(progress.mock.calls).toEqual([
    [1, 0],
    [2, 1],
  ]);
  expect(result?.matches).toBe(1);
  const text = await result!.csv.text();
  expect(text).not.toMatch(/first|never_in_csv|customer_only/);
  expect(text.match(/"second"/g)).toHaveLength(2);
  expect(text).toContain('"Zoë, ""Finance""\nTeam"');
  expect(text).toContain(
    '"month","3","3","JPY","500","1970-01-01T00:00:01.000Z","1970-01-01T00:00:02.000Z"'
  );
  expect(text).toContain('"month","3","","USD","0.025"');
});

it.each(["=1+1", " +1", "-2", "@A", "\t＝3", "\r\n@value", "\uFEFF＋2"])(
  "quotes formula-like customer data %j",
  async (name) => {
    const read = vi.fn(async () =>
      Response.json({ ...page("test"), subscriptions: [row("test", name)] })
    );
    const result = await subscriptionCsv({ ...options, read });
    expect(await result!.csv.text()).toContain("\"'" + name + '"');
  }
);

it("retains a canceled subscription with a deleted customer, without inventing a price", async () => {
  const read = vi.fn(async () =>
    Response.json({
      ...page("old"),
      subscriptions: [
        {
          ...row("old", null),
          status: "canceled",
          customer: { name: null, email: null },
          items: { data: [] },
        },
      ],
    })
  );
  const result = await subscriptionCsv({ ...options, read, search: "OLD" });
  expect(result?.matches).toBe(1);
  expect(await result!.csv.text()).toContain('"old","canceled","",""');
});

it.each([
  ["lost permission", new Response("", { status: 403 })],
  ["upstream timeout", new Response("", { status: 504 })],
  ["wrong viewer", Response.json({ ...page("b"), viewer: "someone-else" })],
  ["unexpected next cursor", Response.json({ ...page("b"), next_page: "b" })],
  ["duplicate ID", Response.json(page("a"))],
  ["missing cursor", Response.json({ ...page("b", true), next_page: null })],
  ["wrong cursor", Response.json({ ...page("b", true), next_page: "a" })],
  ["partial result", Response.json({ ...page("b"), partial: true })],
  ["missing has_more", Response.json({ ...page("b"), has_more: undefined })],
  [
    "empty continuation",
    Response.json({ ...page("b", true), subscriptions: [] }),
  ],
])("rejects the whole file on %s", async (_, response) => {
  const read = vi
    .fn()
    .mockResolvedValueOnce(Response.json(page("a", true)))
    .mockResolvedValueOnce(response);
  await expect(subscriptionCsv({ ...options, read })).rejects.toThrow();
  expect(read).toHaveBeenCalledTimes(2);
});

it("does not request another page after cancellation", async () => {
  let active = true;
  const read = vi.fn(async () => {
    active = false;
    return Response.json(page("a", true));
  });
  expect(
    await subscriptionCsv({ ...options, current: () => active, read })
  ).toBeUndefined();
  expect(read).toHaveBeenCalledTimes(1);
});
