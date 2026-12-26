// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeFirestore } from "./support/fake-firestore";
import {
  adminRequest,
  decodeTestFirebaseToken,
  firebaseToken,
} from "./support/admin-request";

const state = vi.hoisted(() => ({
  db: null as any,
  getUser: null as any,
  /** Every top-level collection a handler opened, in order. */
  opened: [] as string[],
  failAudit: false,
}));
vi.mock("@/lib/firebase/admin", () => ({
  getDb: () => state.db,
  getAdminAuth: () => ({ getUser: state.getUser }),
  verifyFirebaseToken: async (token: string) => decodeTestFirebaseToken(token),
}));
vi.mock("@/lib/dev-auth", () => ({ DEV_BYPASS_ENABLED: false }));

import { GET as userNotificationsGET } from "@/app/api/omi/notifications/user-notifications/route";
import { MARK_READ_TIMEOUT_MS } from "@/lib/deletion-marks";
import { GET as chatLabQuestionsGET } from "@/app/api/omi/chat-lab/questions/route";
import { GET as fairUseUserGET } from "@/app/api/omi/fair-use/user/[uid]/route";
import {
  USER_READ_AUDIT_COLLECTION,
  sanitizeReason,
} from "@/lib/audit-user-read";

const TARGET = "target-user-0001";
const T0 = Date.parse("2026-10-01T12:00:00.000Z");
const iso = (ms: number) => new Date(ms).toISOString();
const PLAIN_TEXT = "Plain notification for the standard conversation";
const PLAIN_SEGMENT = "this is the standard transcript line";
const SAMPLED_QUESTION = "what did we discuss about the acquisition";
const CURATED_QUESTION = "What can Omi do for me today?";

function seed() {
  const db: FakeFirestore = state.db;
  db.table("adminData").set("owner", { owner: true });
  db.table("adminData").set("deputy", { accessRole: "deputy" });
  db.table("adminData").set("admin", { accessRole: "admin" });
  db.table("adminData").set("legacy", { role: "Admin" });
  db.table("adminData").set("support", {
    accessRole: "support",
    email: "support@example.com",
  });
  db.table("adminData").set("viewer", { accessRole: "viewer" });
  // Existing overrides: a deputy denied users:read loses conversation
  // content with it; one denied only users:content:read keeps users:read.
  db.table("adminData").set("deputy-no-users", {
    accessRole: "deputy",
    scopeOverrides: { deny: ["users:read"] },
  });
  db.table("adminData").set("deputy-no-content", {
    accessRole: "deputy",
    scopeOverrides: { deny: ["users:content:read"] },
  });

  db.table("users").set(TARGET, {
    email: "user@example.com",
    name: "User",
    mentor_notification_frequency: 2,
  });
  // An enhanced-protection notification next to an enhanced conversation,
  // and a standard one next to a standard (zlib-compressed) conversation.
  db.table(`users/${TARGET}/messages`).set("m-enh", {
    sender: "ai",
    plugin_id: "mentor",
    text: "CIPHERTEXT-MESSAGE",
    data_protection_level: "enhanced",
    created_at: iso(T0),
  });
  db.table(`users/${TARGET}/messages`).set("m-std", {
    sender: "ai",
    plugin_id: "mentor",
    text: PLAIN_TEXT,
    created_at: iso(T0 + 2 * 3600_000),
  });
  db.table(`users/${TARGET}/messages`).set("m-human", {
    sender: "human",
    text: SAMPLED_QUESTION,
    created_at: iso(T0 - 3600_000),
  });
  // Enhanced protection stores message text encrypted.
  db.table(`users/${TARGET}/messages`).set("m-human-enh", {
    sender: "human",
    text: "CIPHERTEXT-QUESTION",
    data_protection_level: "enhanced",
    created_at: iso(T0 - 2 * 3600_000),
  });
  db.table(`users/${TARGET}/conversations`).set("c-enh", {
    created_at: iso(T0 - 60_000),
    data_protection_level: "enhanced",
    transcript_segments_compressed: true,
    transcript_segments: "CIPHERTEXT-TRANSCRIPT",
    structured: { title: "Enhanced", overview: "" },
  });
  db.table(`users/${TARGET}/conversations`).set("c-std", {
    created_at: iso(T0 + 2 * 3600_000 - 60_000),
    transcript_segments_compressed: true,
    transcript_segments: zlib.deflateSync(
      Buffer.from(JSON.stringify([{ text: PLAIN_SEGMENT, is_user: true }]))
    ),
    structured: { title: "Standard", overview: "" },
  });
  db.table(`users/${TARGET}/memories`).set("mem-enh", {
    content: "CIPHERTEXT-MEMORY",
    data_protection_level: "enhanced",
  });
  db.table(`users/${TARGET}/memories`).set("mem-std", {
    content: "likes green tea",
  });
  db.table(`users/${TARGET}/fair_use_state`).set("current", {
    stage: "warning",
  });
  db.table("admin/chat_lab/questions").set("c1", {
    text: CURATED_QUESTION,
    context_type: "conversations",
  });
}

beforeEach(() => {
  const db = new FakeFirestore();
  const collection = db.collection.bind(db);
  state.opened = [];
  state.failAudit = false;
  (db as any).collection = (name: string) => {
    state.opened.push(name);
    if (name === USER_READ_AUDIT_COLLECTION && state.failAudit) {
      return {
        doc: () => ({
          set: async () => {
            throw new Error("audit store unavailable");
          },
        }),
      };
    }
    return collection(name);
  };
  state.db = db;
  state.getUser = vi.fn(async () => ({ displayName: "Test User" }));
  seed();
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllEnvs();
});

const auditRows = () =>
  (state.db as FakeFirestore).rows(USER_READ_AUDIT_COLLECTION);
const rosterAuditRows = () => (state.db as FakeFirestore).rows("adminAuditLog");
const userReads = () => state.opened.filter((name) => name === "users");

const notifications = (caller: string, query = "") =>
  userNotificationsGET(
    adminRequest(
      firebaseToken(caller),
      "GET",
      `/api/omi/notifications/user-notifications?uid=${TARGET}${query}`
    )
  );
const questions = (caller: string) =>
  chatLabQuestionsGET(
    adminRequest(firebaseToken(caller), "GET", "/api/omi/chat-lab/questions")
  );
const fairUse = (caller: string) =>
  fairUseUserGET(
    adminRequest(
      firebaseToken(caller),
      "GET",
      `/api/omi/fair-use/user/${TARGET}`
    ),
    { params: Promise.resolve({ uid: TARGET }) }
  );

describe("fail-closed user_data.read audit", () => {
  it.each([
    ["user-notifications", () => notifications("owner")],
    ["chat-lab questions with users:content:read", () => questions("owner")],
    ["fair-use user", () => fairUse("owner")],
  ])(
    "%s: a failed audit write answers 500 and reads no user data",
    async (_name, run) => {
      state.failAudit = true;
      const response = await run();
      expect(response.status).toBe(500);
      const body = JSON.stringify(await response.json());
      expect(body).not.toContain(SAMPLED_QUESTION);
      expect(body).not.toContain(CURATED_QUESTION);
      expect(userReads()).toEqual([]);
      expect(state.getUser).not.toHaveBeenCalled();
      expect(auditRows()).toEqual([]);
    }
  );

  it("writes the entry before the first user read", async () => {
    for (const run of [
      () => notifications("owner"),
      () => questions("owner"),
      () => fairUse("owner"),
    ]) {
      state.opened = [];
      expect((await run()).status).toBe(200);
      const audit = state.opened.indexOf(USER_READ_AUDIT_COLLECTION);
      expect(audit).toBeGreaterThanOrEqual(0);
      expect(state.opened.indexOf("users")).toBeGreaterThan(audit);
    }
  });

  it("records who read which fields of whose account, never the data", async () => {
    const response = await notifications(
      "admin",
      `&reason=${encodeURIComponent("ticket 42\n\tfollow-up")}`
    );
    expect(response.status).toBe(200);
    const rows = auditRows();
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      action: "user_data.read",
      actor: { uid: "admin", email: null },
      targetUid: TARGET,
      route: "GET /api/omi/notifications/user-notifications",
      fieldsAccessed: expect.arrayContaining(["messages", "conversations"]),
      reason: "ticket 42 follow-up",
    });
    expect(Date.parse(rows[0].timestamp)).not.toBeNaN();
    const stored = JSON.stringify(rows[0]);
    for (const content of [PLAIN_TEXT, PLAIN_SEGMENT, "likes green tea"]) {
      expect(stored).not.toContain(content);
    }
  });

  it("samples chat-lab messages only after auditing a sweep with no single target", async () => {
    const response = await questions("deputy");
    expect(response.status).toBe(200);
    expect(JSON.stringify(await response.json())).toContain(SAMPLED_QUESTION);
    expect(auditRows()).toEqual([
      expect.objectContaining({
        action: "user_data.read",
        actor: { uid: "deputy", email: null },
        targetUid: null,
        route: "GET /api/omi/chat-lab/questions",
        fieldsAccessed: ["messages"],
      }),
    ]);
  });

  it.each([
    ["is being deleted", { wipe_status: "pending_deletion" }, false],
    ["kept its account", { wipe_status: "cancelled" }, true],
  ])(
    "samples the messages of an owner who %s only if the account is kept",
    async (_case, deletion, sampled) => {
      state.db.table("account_deletions").set(TARGET, deletion);
      const body = JSON.stringify(await (await questions("deputy")).json());
      expect(body.includes(SAMPLED_QUESTION)).toBe(sampled);
      expect(body).toContain(CURATED_QUESTION);
    }
  );

  it.each<[string, () => Promise<never>]>([
    ["fail", () => Promise.reject(new Error("synthetic read failure"))],
    ["never end", () => new Promise<never>(() => {})],
  ])("samples nobody when the deletion reads %s", async (_case, getAll) => {
    state.db.getAll = getAll;
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    try {
      const response = questions("deputy");
      await vi.advanceTimersByTimeAsync(MARK_READ_TIMEOUT_MS);
      const body = JSON.stringify(await (await response).json());
      expect(body).not.toContain(SAMPLED_QUESTION);
      expect(body).toContain(CURATED_QUESTION);
    } finally {
      vi.useRealTimers();
    }
  });

  it("checks the account it always samples like any other", async () => {
    const getAll = vi.spyOn(state.db, "getAll");
    await questions("deputy");
    const [fixed] = getAll.mock.calls[0] as { id: string }[];
    expect(fixed.id).not.toBe(TARGET);
    const own = "how long did the planning meeting take";
    state.db.table(`users/${fixed.id}/messages`).set("m", {
      sender: "human",
      text: own,
      created_at: "2026-07-01T09:00:00Z",
    });
    const sampled = async () =>
      JSON.stringify(await (await questions("deputy")).json()).includes(own);
    expect(await sampled()).toBe(true);
    state.db
      .table("account_deletions")
      .set(fixed.id, { wipe_status: "pending_deletion" });
    expect(await sampled()).toBe(false);
  });

  it("keeps reads out of the team audit log that team:read and the agent can list", async () => {
    for (const run of [
      () => notifications("owner"),
      () => questions("owner"),
      () => fairUse("support"),
    ]) {
      expect((await run()).status).toBe(200);
    }
    expect(auditRows()).toHaveLength(3);
    expect(rosterAuditRows()).toEqual([]);
    expect(state.opened).not.toContain("adminAuditLog");
  });

  it("omits the reason when none is sent, and caps a long one", () => {
    expect(sanitizeReason(null)).toBeUndefined();
    expect(sanitizeReason("   \n ")).toBeUndefined();
    expect(sanitizeReason("x".repeat(500))).toHaveLength(200);
  });
});

describe("users:content:read", () => {
  it("refuses support on user-notifications before any audit or read", async () => {
    const response = await notifications("support");
    expect(response.status).toBe(403);
    expect(auditRows()).toEqual([]);
    expect(userReads()).toEqual([]);
  });

  it("serves support curated chat-lab questions only, unaudited, even when the audit store is down", async () => {
    state.failAudit = true;
    const response = await questions("support");
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.questions).toEqual([
      { id: "c1", text: CURATED_QUESTION, context_type: "conversations" },
    ]);
    expect(JSON.stringify(body)).not.toContain(SAMPLED_QUESTION);
    expect(userReads()).toEqual([]);
    expect(state.opened).not.toContain(USER_READ_AUDIT_COLLECTION);
  });

  it("keeps support on fair-use user detail, with the read audited", async () => {
    const response = await fairUse("support");
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({
      uid: TARGET,
      profile: { email: "user@example.com", name: "User" },
    });
    expect(auditRows()).toEqual([
      expect.objectContaining({
        action: "user_data.read",
        actor: { uid: "support", email: "support@example.com" },
        targetUid: TARGET,
        route: "GET /api/omi/fair-use/user/[uid]",
      }),
    ]);
  });

  it.each(["owner", "deputy", "admin", "legacy"])(
    "%s keeps user-notifications",
    async (caller) => {
      const response = await notifications(caller);
      expect(response.status).toBe(200);
      expect(auditRows()).toHaveLength(1);
    }
  );

  it("follows an existing users:read denial to conversation content", async () => {
    expect((await notifications("deputy-no-users")).status).toBe(403);
    const body = await (await questions("deputy-no-users")).json();
    expect(JSON.stringify(body)).not.toContain(SAMPLED_QUESTION);
    expect(body.questions).toEqual([
      { id: "c1", text: CURATED_QUESTION, context_type: "conversations" },
    ]);
    expect((await fairUse("deputy-no-users")).status).toBe(403);
    expect(auditRows()).toEqual([]);
    expect(userReads()).toEqual([]);
  });

  it("denies conversation content alone while keeping users:read", async () => {
    expect((await notifications("deputy-no-content")).status).toBe(403);
    const body = await (await questions("deputy-no-content")).json();
    expect(JSON.stringify(body)).not.toContain(SAMPLED_QUESTION);
    expect(auditRows()).toEqual([]);
    expect(userReads()).toEqual([]);

    const fairUseResponse = await fairUse("deputy-no-content");
    expect(fairUseResponse.status).toBe(200);
    expect(auditRows()).toEqual([
      expect.objectContaining({
        actor: { uid: "deputy-no-content", email: null },
        targetUid: TARGET,
      }),
    ]);
  });

  it("refuses a viewer on user-notifications", async () => {
    expect((await notifications("viewer")).status).toBe(403);
    expect(userReads()).toEqual([]);
  });
});

describe("enhanced data protection in chat-lab sampling", () => {
  it("skips enhanced messages instead of sampling their ciphertext", async () => {
    (state.db as FakeFirestore).table("admin/chat_lab/questions").delete("c1");
    const response = await questions("owner");
    expect(response.status).toBe(200);
    const text = JSON.stringify(await response.json());
    expect(text).toContain(SAMPLED_QUESTION);
    expect(text.toLowerCase()).not.toContain("ciphertext");
  });
});

describe("enhanced data protection in user-notifications", () => {
  it("never decrypts or returns enhanced ciphertext, even with a key configured", async () => {
    vi.stubEnv("ENCRYPTION_SECRET", "would-have-decrypted");
    const response = await notifications("owner");
    expect(response.status).toBe(200);
    const body = await response.json();
    const text = JSON.stringify(body);
    expect(text).not.toContain("CIPHERTEXT");

    const byId = Object.fromEntries(
      body.notifications.map((n: any) => [n.id, n])
    );
    expect(byId["m-enh"].text).toBe("[not available]");
    expect(byId["m-enh"].conversation_context).toEqual([
      { id: "c-enh", title: "Enhanced", overview: "", transcript: "" },
    ]);
    // A standard transcript still flows; message text and memories never do.
    expect(byId["m-std"].text).toBe("[not available]");
    expect(byId["m-std"].conversation_context[0].transcript).toContain(
      PLAIN_SEGMENT
    );
    expect(body.user_context.user_facts).toBe("[not available]");
  });

  it("holds no decryption code or key", () => {
    const source = readFileSync(
      path.join(
        __dirname,
        "../../app/api/omi/notifications/user-notifications/route.ts"
      ),
      "utf8"
    );
    expect(source).not.toMatch(/ENCRYPTION_SECRET|createDecipheriv|hkdf/);
  });
});
