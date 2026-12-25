// @vitest-environment node
import zlib from "node:zlib";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeDocRef, FakeFirestore } from "./support/fake-firestore";
import {
  adminRequest,
  decodeTestFirebaseToken,
  firebaseToken,
} from "./support/admin-request";

const state = vi.hoisted(() => ({ db: null as any }));
vi.mock("@/lib/firebase/admin", () => ({
  getDb: () => state.db,
  getAdminAuth: () => ({ getUser: async () => ({ displayName: "Test" }) }),
  verifyFirebaseToken: async (token: string) => decodeTestFirebaseToken(token),
}));
vi.mock("@/lib/dev-auth", () => ({ DEV_BYPASS_ENABLED: false }));

import { GET as userNotificationsGET } from "@/app/api/omi/notifications/user-notifications/route";
import { GET as fairUseUserGET } from "@/app/api/omi/fair-use/user/[uid]/route";
import { GET as fairUseCaseGET } from "@/app/api/omi/fair-use/case/[caseRef]/route";

const UID = "synthetic-user-0001";
const T0 = Date.parse("2026-10-01T12:00:00.000Z");
const iso = (ms: number) => new Date(ms).toISOString();
const claim = (conversation_id: string) => ({
  conversation_id,
  start: iso(T0),
  end: iso(T0 + 60_000),
});
const table = (name: string) =>
  (state.db as FakeFirestore).table(`users/${UID}/${name}`);
const mark = (id: string) =>
  table("deleted_conversations").set(id, { conversation_id: id });

let inflate: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  state.db = new FakeFirestore();
  state.db.table("adminData").set("owner", { owner: true });
  state.db.table("users").set(UID, { email: "user@example.com" });
  inflate = vi.spyOn(zlib, "inflateSync");
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  vi.restoreAllMocks();
});

/** A conversation whose every text field carries the word SECRET. */
function conversation(id: string, extra: Record<string, unknown> = {}) {
  table("conversations").set(id, {
    created_at: iso(T0),
    transcript_segments_compressed: true,
    transcript_segments: zlib.deflateSync(
      Buffer.from(JSON.stringify([{ text: "SECRET words", is_user: true }]))
    ),
    structured: { title: "SECRET title", overview: "SECRET overview" },
    ...extra,
  });
}

/** One notification; without links it is matched to a conversation by time. */
function notification(memories_id: string[] = []) {
  table("messages").set("m1", {
    sender: "ai",
    plugin_id: "mentor",
    text: "A notification",
    memories_id,
    created_at: iso(T0 + 60_000),
  });
}

async function readNotifications() {
  const response = await userNotificationsGET(
    adminRequest(
      firebaseToken("owner"),
      "GET",
      `/api/omi/notifications/user-notifications?uid=${UID}`
    )
  );
  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.notifications).toHaveLength(1);
  expect(body.notifications[0].text).toBe("A notification");
  return { body, context: body.notifications[0].conversation_context };
}

async function expectHidden() {
  const { body, context } = await readNotifications();
  expect(context).toEqual([]);
  expect(JSON.stringify(body)).not.toContain("SECRET");
  expect(inflate).not.toHaveBeenCalled();
}

/** Fail any batched read that touches one of the owner's collections. */
function failReads(collection: string) {
  const getAll = state.db.getAll.bind(state.db);
  state.db.getAll = async (...args: unknown[]) => {
    const touched = args.some(
      (arg) =>
        arg instanceof FakeDocRef && arg.collectionName.endsWith(collection)
    );
    if (touched) throw new Error("synthetic read failure");
    return getAll(...args);
  };
}

const HIDDEN_ROWS: [string, Record<string, unknown>][] = [
  ["deleted", { recording: true, deleted: true }],
  ["erased", { recording: true, v3_audio_erased: true }],
  ["waiting for its audio purge", { v3_audio_purge_pending: true }],
  ["absorbed", { sync_merged_into: "c2" }],
  [
    "partly deleted, with living claims",
    {
      recording: true,
      claims: [claim("card")],
      deleted_spans: [claim("gone")],
    },
  ],
  ["partly deleted by a copy", { v3_backfill_deleted_copies: ["gone"] }],
  ["malformed deleted flag", { deleted: "no" }],
  ["malformed erased flag", { v3_audio_erased: 0 }],
  ["malformed deleted_spans", { deleted_spans: "none" }],
  ["malformed merge link", { sync_merged_into: 7 }],
  ["malformed claims", { recording: true, claims: "card" }],
  ["malformed claim id", { recording: true, claims: [claim("a/b")] }],
  [
    "claim without bounds",
    { recording: true, claims: [{ conversation_id: "card" }] },
  ],
];

describe("user-notifications conversation context", () => {
  describe.each([
    ["matched by time", [] as string[]],
    ["linked from the message", ["c1"]],
  ])("%s", (_name, links) => {
    beforeEach(() => notification(links));

    it.each(HIDDEN_ROWS)("hides a row that is %s", async (_case, marks) => {
      conversation("c1", marks);
      await expectHidden();
    });

    it("hides a row that only has a deletion marker", async () => {
      conversation("c1");
      mark("c1");
      await expectHidden();
    });

    it("hides a recording whose claiming card has a deletion marker", async () => {
      conversation("c1", {
        recording: true,
        claims: [claim("kept"), claim("card")],
      });
      mark("card");
      await expectHidden();
    });

    it("shows no conversation text when the markers cannot be read", async () => {
      conversation("c1");
      failReads("deleted_conversations");
      await expectHidden();
    });

    it("shows no conversation text when a marker result is missing", async () => {
      conversation("c1");
      const getAll = state.db.getAll.bind(state.db);
      state.db.getAll = async (...args: any[]) =>
        args[0].collectionName.endsWith("deleted_conversations")
          ? []
          : getAll(...args);
      await expectHidden();
    });

    it.each([
      ["without marks", {}],
      [
        "with clear marks",
        {
          recording: true,
          deleted: false,
          v3_audio_erased: null,
          v3_audio_purge_pending: false,
          deleted_spans: [],
          claims: [claim("card")],
        },
      ],
    ])("still shows a normal row %s", async (_case, marks) => {
      conversation("c1", marks);
      const { context } = await readNotifications();
      expect(context).toEqual([
        {
          id: "c1",
          title: "SECRET title",
          overview: "SECRET overview",
          transcript: "[User]: SECRET words",
        },
      ]);
      expect(inflate).toHaveBeenCalledTimes(1);
    });
  });

  it("does not put another conversation in place of a hidden one", async () => {
    conversation("other", { created_at: iso(T0 - 60_000) });
    conversation("c1", { deleted: true });
    notification();
    await expectHidden();
    notification(["c1"]);
    await expectHidden();
  });

  it("keeps the visible one of two linked conversations", async () => {
    conversation("c1", { deleted: true });
    conversation("c2");
    notification(["c1", "c2"]);
    const { context } = await readNotifications();
    expect(context.map((c: { id: string }) => c.id)).toEqual(["c2"]);
    expect(inflate).toHaveBeenCalledTimes(1);
  });

  it("reads every marker in one batch", async () => {
    for (const id of ["c1", "c2", "c3"]) conversation(id);
    table("memories").set("m", { content: "a fact", memory_id: "c4" });
    notification();
    const getAll = vi.spyOn(state.db, "getAll");
    await readNotifications();
    expect(getAll).toHaveBeenCalledTimes(1);
    expect(getAll.mock.calls[0]).toHaveLength(4);
  });
});

describe("user-notifications memories", () => {
  beforeEach(() => notification());

  const facts = async () =>
    (await readNotifications()).body.user_context.user_facts as string;

  it.each<[string, Record<string, unknown>]>([
    ["linked by memory_id", { memory_id: "gone" }],
    ["linked by conversation_id", { conversation_id: "gone" }],
    ["with evidence from it", { evidence: [{ source_id: "gone" }] }],
    ["with a malformed link", { conversation_id: 7 }],
    ["with malformed evidence", { evidence: "gone" }],
    ["with a malformed deleted flag", { deleted: "yes" }],
  ])("hides a memory %s", async (_case, fields) => {
    mark("gone");
    table("memories").set("m", { content: "SECRET fact", ...fields });
    table("memories").set("ok", { content: "a kept fact", memory_id: "alive" });
    const text = await facts();
    expect(text).not.toContain("SECRET");
    expect(text).toContain("a kept fact");
  });

  it("hides linked memories, and keeps typed ones, when markers fail", async () => {
    failReads("deleted_conversations");
    table("memories").set("m", { content: "SECRET fact", memory_id: "c1" });
    table("memories").set("typed", {
      content: "a typed fact",
      manually_added: true,
    });
    const text = await facts();
    expect(text).not.toContain("SECRET");
    expect(text).toContain("a typed fact");
  });
});

describe("fair-use classifier evidence", () => {
  const entry = (conversation_id: unknown, title: string) => ({
    conversation_id,
    title,
    reason: `${title} looks like a book`,
  });
  const classifier = (evidence: unknown) => ({
    misuse_score: 0.8,
    usage_type: "audiobook",
    evidence,
    reasoning: "SECRET title and others",
  });
  const event = (evidence: unknown) =>
    table("fair_use_events").set("e1", {
      case_ref: "FU-1",
      created_at: iso(T0),
      classifier: classifier(evidence),
    });

  const routes: [string, () => Promise<any>][] = [
    [
      "user detail",
      async () => {
        const response = await fairUseUserGET(
          adminRequest(firebaseToken("owner"), "GET", "/x"),
          { params: Promise.resolve({ uid: UID }) }
        );
        expect(response.status).toBe(200);
        return (await response.json()).events[0];
      },
    ],
    [
      "case lookup",
      async () => {
        const response = await fairUseCaseGET(
          adminRequest(firebaseToken("owner"), "GET", "/x"),
          { params: Promise.resolve({ caseRef: "FU-1" }) }
        );
        expect(response.status).toBe(200);
        return response.json();
      },
    ],
  ];

  describe.each(routes)("%s", (_name, read) => {
    const expectDropped = async () => {
      const result = await read();
      expect(JSON.stringify(result)).not.toContain("SECRET");
      expect(result.classifier).toMatchObject({
        misuse_score: 0.8,
        usage_type: "audiobook",
      });
      return result.classifier.evidence;
    };

    it.each<[string, () => void]>([
      ["marked deleted", () => (conversation("c1"), mark("c1"))],
      ["flagged on its row", () => conversation("c1", { deleted: true })],
      ["gone", () => {}],
      [
        "unreadable",
        () => (conversation("c1"), failReads("deleted_conversations")),
      ],
      ["unavailable", () => (conversation("c1"), failReads("/conversations"))],
    ])("drops the title of a conversation that is %s", async (_case, setUp) => {
      event([entry("c1", "SECRET title")]);
      setUp();
      expect(await expectDropped()).toEqual([]);
    });

    it("keeps the evidence of living conversations beside a deleted one", async () => {
      conversation("c1", { deleted: true });
      conversation("c2");
      event([entry("c1", "SECRET title"), entry("c2", "Chapter 2")]);
      expect(await expectDropped()).toEqual([entry("c2", "Chapter 2")]);
    });

    it.each([
      ["without a conversation id", [{ title: "SECRET title" }]],
      ["that is not a list", "SECRET title"],
    ])("drops evidence %s", async (_case, evidence) => {
      event(evidence);
      expect(await expectDropped()).toEqual([]);
    });

    it("returns evidence of living conversations unchanged", async () => {
      conversation("c1");
      event([entry("c1", "SECRET title")]);
      expect((await read()).classifier).toEqual(
        classifier([entry("c1", "SECRET title")])
      );
    });

    it("returns events without evidence unchanged", async () => {
      event([]);
      expect((await read()).classifier).toEqual(classifier([]));
    });
  });
});
