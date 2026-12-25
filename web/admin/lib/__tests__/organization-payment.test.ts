// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from "vitest";
import { FakeAuth, FakeFirestore } from "./support/fake-firestore";
import {
  adminRequest,
  decodeTestFirebaseToken,
  firebaseToken,
} from "./support/admin-request";

// toDate sits on the prototype, so the fake store can clone the stored value.
class FakeTimestamp {
  toDate() {
    return new Date(0);
  }
}

const state = vi.hoisted(() => ({
  db: null as any,
  auth: null as any,
  retrieve: vi.fn(),
}));
vi.mock("@/lib/firebase/admin", () => ({
  default: {
    firestore: { Timestamp: { now: () => new FakeTimestamp() } },
  },
  getDb: () => state.db,
  getAdminAuth: () => ({
    getUser: (uid: string) => state.auth.getUser(uid),
    getUserByEmail: async () => {
      throw { code: "auth/user-not-found" };
    },
  }),
  verifyFirebaseToken: async (token: string) => decodeTestFirebaseToken(token),
}));
vi.mock("@/lib/dev-auth", () => ({ DEV_BYPASS_ENABLED: false }));
vi.mock("@/lib/stripe", () => ({
  getStripeRead: () => ({ paymentIntents: { retrieve: state.retrieve } }),
}));
vi.mock("@/lib/utils/user-subscription", () => ({
  updateUserSubscriptionDetails: vi.fn(async () => {}),
}));

import { POST } from "@/app/api/organizations/route";
import { PATCH } from "@/app/api/organizations/[id]/route";

const patch = (body: unknown) =>
  PATCH(
    adminRequest(
      firebaseToken("owner"),
      "PATCH",
      "/api/organizations/org1",
      body
    ),
    { params: Promise.resolve({ id: "org1" }) }
  );
const create = (body: object) =>
  POST(
    adminRequest(firebaseToken("owner"), "POST", "/api/organizations", {
      organisation_name: "New",
      admin_name: "Ann",
      admin_email: "ann@example.com",
      ...body,
    })
  );
const payment = (overrides: object) => ({
  id: "pi_1",
  created: 1_760_000_000,
  customer: "cus_1",
  status: "succeeded",
  latest_charge: { refunded: false },
  ...overrides,
});

beforeEach(() => {
  state.db = new FakeFirestore();
  state.auth = new FakeAuth();
  state.db.table("adminData").set("owner", {
    owner: true,
    email: "owner@omi.me",
  });
  state.db.table("organisations").set("org1", {
    organisation_name: "Acme",
    max_seats: 5,
    employees: [],
  });
  state.retrieve.mockReset();
  vi.spyOn(console, "info").mockImplementation(() => {});
  vi.spyOn(console, "log").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe.each([
  ["attaching", patch],
  ["creating with", create],
])("%s a Stripe payment", (_name, call) => {
  it.each([
    [{ status: "requires_payment_method" }, "has not been completed"],
    [{ status: "canceled" }, "has not been completed"],
    [{ latest_charge: { refunded: true } }, "was refunded"],
  ])("refuses %j", async (overrides, message) => {
    state.retrieve.mockResolvedValue(payment(overrides));
    const res = await call({ stripe_payment_id: "pi_1" });
    expect(res.status).toBe(400);
    expect((await res.json()).error).toContain(message);
    expect(
      state.db.table("organisations").get("org1").subscription
    ).toBeUndefined();
  });

  it("accepts a completed payment", async () => {
    state.retrieve.mockResolvedValue(payment({}));
    const res = await call({ stripe_payment_id: "pi_1" });
    expect(res.status).toBe(200);
  });
});

describe("max seats", () => {
  it("can be cleared to unlimited", async () => {
    const res = await patch({ max_seats: null });
    expect(res.status).toBe(200);
    expect(state.db.table("organisations").get("org1").max_seats).toBeNull();
  });

  it("still refuses a negative number", async () => {
    expect((await patch({ max_seats: -1 })).status).toBe(400);
  });
});
