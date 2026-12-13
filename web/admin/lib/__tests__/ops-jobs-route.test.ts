// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeAuth, FakeFirestore } from "./support/fake-firestore";
import {
  adminRequest,
  decodeTestFirebaseToken,
  firebaseToken,
} from "./support/admin-request";

const state = vi.hoisted(() => ({
  db: null as any,
  auth: null as any,
  fetch: vi.fn(),
}));
vi.mock("@/lib/firebase/admin", () => ({
  getDb: () => state.db,
  getAdminAuth: () => state.auth,
  verifyFirebaseToken: async (token: string) => decodeTestFirebaseToken(token),
}));
vi.mock("@/lib/dev-auth", () => ({ DEV_BYPASS_ENABLED: false }));
vi.mock("google-auth-library", async (importOriginal) => ({
  ...(await importOriginal<typeof import("google-auth-library")>()),
  GoogleAuth: class {
    async getIdTokenClient(audience: string) {
      return {
        getRequestHeaders: async () =>
          new Headers({ authorization: `Bearer id-token-for:${audience}` }),
      };
    }
  },
}));

import { GET, PATCH } from "@/app/api/omi/ops/jobs/route";
import { GET as HISTORY } from "@/app/api/omi/ops/jobs/history/route";
import { CONTROL_TOWER_ORIGIN } from "@/lib/ops-jobs";

const ROW = {
  id: "studio:com.example.job",
  name: "com.example.job",
  machine: "studio",
  enabled: true,
  last_status: "ok",
  runs_total: 3,
  errors_total: 0,
  command: "/Users/someone/run.sh --token abc",
  source_state: "loaded",
};

beforeEach(() => {
  state.db = new FakeFirestore();
  state.auth = new FakeAuth();
  state.db.table("adminData").set("owner", { owner: true, email: "owner@omi.me" });
  state.db.table("adminData").set("viewer", { accessRole: "viewer" });
  state.db.table("adminData").set("finance", { accessRole: "finance" });
  state.fetch.mockReset();
  vi.stubGlobal("fetch", state.fetch);
  vi.spyOn(console, "info").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status });

describe("GET /api/omi/ops/jobs", () => {
  it("calls Control Tower with the runtime's Google ID token and drops fields the page does not show", async () => {
    state.fetch.mockResolvedValue(json({ jobs: [ROW], machines: [{ machine: "studio", last_sync_at: null }] }));
    const res = await GET(adminRequest(firebaseToken("owner"), "GET", "/api/omi/ops/jobs"));
    expect(res.status).toBe(200);
    const [url, init] = state.fetch.mock.calls[0];
    expect(url).toBe(`${CONTROL_TOWER_ORIGIN}/api/jobs`);
    expect(init.headers.Authorization).toBe(`Bearer id-token-for:${CONTROL_TOWER_ORIGIN}`);
    const body = await res.json();
    expect(body.jobs[0].id).toBe(ROW.id);
    expect(body.jobs[0]).not.toHaveProperty("command");
    expect(body.jobs[0]).not.toHaveProperty("source_state");
  });

  it("needs ops:read", async () => {
    for (const uid of ["viewer", "finance"]) {
      const res = await GET(adminRequest(firebaseToken(uid), "GET", "/api/omi/ops/jobs"));
      expect(res.status).toBe(403);
    }
    expect(state.fetch).not.toHaveBeenCalled();
  });

  it("answers 502 when Control Tower is down", async () => {
    state.fetch.mockResolvedValue(json({ error: "x" }, 500));
    const res = await GET(adminRequest(firebaseToken("owner"), "GET", "/api/omi/ops/jobs"));
    expect(res.status).toBe(502);
  });
});

describe("PATCH /api/omi/ops/jobs", () => {
  it("switches a job and records who did it", async () => {
    state.fetch.mockResolvedValue(json({ id: ROW.id, enabled: false }));
    const res = await PATCH(
      adminRequest(firebaseToken("owner"), "PATCH", "/api/omi/ops/jobs", {
        id: ROW.id,
        enabled: false,
        note: "paused for the holidays",
      })
    );
    expect(res.status).toBe(200);
    const [url, init] = state.fetch.mock.calls[0];
    expect(url).toBe(`${CONTROL_TOWER_ORIGIN}/api/jobs`);
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body)).toEqual({
      id: ROW.id,
      enabled: false,
      actor: "owner@omi.me",
      note: "paused for the holidays",
    });
  });

  it("rejects bad input before calling Control Tower", async () => {
    for (const body of [{ id: ROW.id }, { id: "no-machine", enabled: true }, { id: ROW.id, enabled: "no" }]) {
      const res = await PATCH(adminRequest(firebaseToken("owner"), "PATCH", "/api/omi/ops/jobs", body));
      expect(res.status).toBe(400);
    }
    expect(state.fetch).not.toHaveBeenCalled();
  });

  it("needs ops:write", async () => {
    const res = await PATCH(
      adminRequest(firebaseToken("viewer"), "PATCH", "/api/omi/ops/jobs", { id: ROW.id, enabled: false })
    );
    expect(res.status).toBe(403);
    expect(state.fetch).not.toHaveBeenCalled();
  });
});

describe("GET /api/omi/ops/jobs/history", () => {
  it("asks for one job's history", async () => {
    state.fetch.mockResolvedValue(json({ runs: [], events: [] }));
    const res = await HISTORY(
      adminRequest(firebaseToken("owner"), "GET", `/api/omi/ops/jobs/history?id=${encodeURIComponent(ROW.id)}`)
    );
    expect(res.status).toBe(200);
    expect(state.fetch.mock.calls[0][0]).toBe(
      `${CONTROL_TOWER_ORIGIN}/api/history?job=${encodeURIComponent(ROW.id)}&limit=30`
    );
  });

  it("passes Control Tower's 404 through", async () => {
    state.fetch.mockResolvedValue(json({ error: "no such job" }, 404));
    const res = await HISTORY(
      adminRequest(firebaseToken("owner"), "GET", `/api/omi/ops/jobs/history?id=${encodeURIComponent("laptop:x")}`)
    );
    expect(res.status).toBe(404);
  });
});
