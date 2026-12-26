// @vitest-environment node
import zlib from "node:zlib";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeDocRef, FakeFirestore } from "./support/fake-firestore";
import {
  adminRequest,
  decodeTestFirebaseToken,
  firebaseToken,
} from "./support/admin-request";

const state = vi.hoisted(() => ({
  db: null as any,
  accountCreated: undefined as string | undefined,
}));
vi.mock("@/lib/firebase/admin", () => ({
  getDb: () => state.db,
  getAdminAuth: () => ({
    getUser: async () => ({
      displayName: "Test",
      metadata: { creationTime: state.accountCreated },
    }),
  }),
  verifyFirebaseToken: async (token: string) => decodeTestFirebaseToken(token),
}));
vi.mock("@/lib/dev-auth", () => ({ DEV_BYPASS_ENABLED: false }));

import { GET as userNotificationsGET } from "@/app/api/omi/notifications/user-notifications/route";
import { MARK_READ_TIMEOUT_MS, MAX_MARK_DOCUMENTS } from "@/lib/deletion-marks";
import { GET as fairUseUserGET } from "@/app/api/omi/fair-use/user/[uid]/route";
import { GET as fairUseCaseGET } from "@/app/api/omi/fair-use/case/[caseRef]/route";
import { GET as fairUseFlaggedGET } from "@/app/api/omi/fair-use/flagged/route";

const UID = "synthetic-user-0001";
const T0 = Date.parse("2026-11-02T12:00:00.000Z");
const iso = (ms: number) => new Date(ms).toISOString();
const MINUTE = 60_000;
/** Part of a recording, in minutes from T0. */
const part = (conversation_id: string, start: number, end: number) => ({
  conversation_id,
  start: iso(T0 + start * MINUTE),
  end: iso(T0 + end * MINUTE),
});
const claim = (conversation_id: string) => part(conversation_id, 0, 1);
const table = (name: string) =>
  (state.db as FakeFirestore).table(`users/${UID}/${name}`);
const mark = (id: string) =>
  table("deleted_conversations").set(id, { conversation_id: id });

let inflate: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  state.db = new FakeFirestore();
  state.db.table("adminData").set("owner", { owner: true });
  state.db.table("users").set(UID, { email: "user@example.com" });
  state.accountCreated = iso(T0 - 1e9);
  // AI text whose source nothing proves: always there, never returned.
  table("memories").set("m", { content: "SECRET fact", manually_added: true });
  table("goals").set("g", {
    is_active: true,
    source: "user",
    title: "SECRET goal",
  });
  inflate = vi.spyOn(zlib, "inflateSync");
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(console, "warn").mockImplementation(() => {});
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
      Buffer.from(
        JSON.stringify([
          { text: "SECRET words", is_user: true, start: 0, end: 1 },
        ])
      )
    ),
    structured: { title: "SECRET title", overview: "SECRET overview" },
    ...extra,
  });
}

/**
 * A conversation made from recordings: minutes 0 to 10 after T0, all claimed
 * on `rec` unless a test says otherwise.
 */
function card(
  id: string,
  v3_recording_ids: unknown = ["rec"],
  extra: Record<string, unknown> = {}
) {
  conversation(id, {
    id,
    v3_derived: true,
    v3_recording_ids,
    started_at: iso(T0),
    finished_at: iso(T0 + 10 * MINUTE),
    ...extra,
  });
}
/** A recording of minutes 0 to 60, far from any notification by default. */
function recording(id: string, extra: Record<string, unknown> = {}) {
  conversation(id, {
    id,
    recording: true,
    created_at: iso(T0 - 24 * 60 * MINUTE),
    started_at: iso(T0),
    finished_at: iso(T0 + 60 * MINUTE),
    claims: [part("c1", 0, 10)],
    ...extra,
  });
}

/** One notification; without links it is matched to a conversation by time. */
function notification(memories_id: unknown = [], sentAt = T0 + MINUTE) {
  table("messages").set("m1", {
    sender: "ai",
    plugin_id: "mentor",
    text: "SECRET message",
    memories_id,
    created_at: iso(sentAt),
  });
}

async function readNotifications(sentAt = T0 + MINUTE) {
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
  const [{ conversation_context: context, ...rest }] = body.notifications;
  // Staff always see that something was sent, when, and by what.
  expect(rest).toEqual({
    id: "m1",
    text: "[not available]",
    created_at: iso(sentAt),
    sender: "ai",
    plugin_id: "mentor",
  });
  expect(body.user_context).toMatchObject({
    user_facts: "[not available]",
    goals: "[not available]",
  });
  expect(JSON.stringify(body)).not.toMatch(/SECRET (message|fact|goal)/);
  return { body, context };
}

const shownIds = async () =>
  (await readNotifications()).context.map((c: { id: string }) => c.id);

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
  ["deleted", { deleted: true }],
  ["deleted in the older field", { is_deleted: true }],
  ["erased", { v3_audio_erased: true }],
  ["waiting for its audio purge", { v3_audio_purge_pending: true }],
  ["absorbed", { sync_merged_into: "c2" }],
  [
    "partly deleted, with living claims",
    {
      claims: [claim("card")],
      deleted_spans: [claim("gone")],
    },
  ],
  [
    "partly deleted, with the cut still to come",
    { claims: [claim("card")], send_blocked_spans: [claim("gone")] },
  ],
  ["partly deleted by a copy", { v3_backfill_deleted_copies: ["gone"] }],
  ["malformed deleted flag", { deleted: "no" }],
  ["malformed erased flag", { v3_audio_erased: 0 }],
  ["malformed deleted_spans", { deleted_spans: "none" }],
  ["malformed merge link", { sync_merged_into: 7 }],
  ["malformed claims", { claims: "card" }],
  ["malformed claim id", { claims: [claim("a/b")] }],
  ["claim without bounds", { claims: [{ conversation_id: "card" }] }],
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

    it("hides a row with a claim of a deleted conversation", async () => {
      conversation("c1", { claims: [claim("kept"), claim("card")] });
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
          recording: false,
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

  it.each<[string, unknown, boolean]>([
    ["waiting in its grace period", "pending_deletion", false],
    ["being erased", "running", false],
    ["held", "blocked_operational_hold", false],
    ["erased", "completed", false],
    ["in a state nobody knows", undefined, false],
    ["cancelled", "cancelled", true],
    ["stopped by billing", " billing_failed ", true],
  ])(
    "follows an account deletion that is %s",
    async (_case, wipe_status, shown) => {
      state.db.table("account_deletions").set(UID, { uid: UID, wipe_status });
      conversation("c1");
      notification(["c1"]);
      const { body } = await readNotifications();
      expect(body.user_context.user_name).toBe(shown ? "Test" : "User");
      if (!shown) return expectHidden();
      expect(await shownIds()).toEqual(["c1"]);
    }
  );

  it("shows nothing when the account deletion cannot be read", async () => {
    conversation("c1");
    notification();
    failReads("account_deletions");
    await expectHidden();
    expect((await readNotifications()).body.partial).toBe(true);
    expect(console.warn).toHaveBeenCalledWith(
      "Hid content: 1 deletion marks were not read"
    );
  });

  it("reads the marks of all rows in one batch", async () => {
    for (const id of ["c1", "c2", "c3"]) conversation(id);
    notification();
    const getAll = vi.spyOn(state.db, "getAll");
    await readNotifications();
    // The account's own deletion with its field mask, then three markers.
    expect(getAll.mock.calls.map((refs) => refs.length)).toEqual([2, 3]);
  });

  it("never opens the AI text whose source nothing proves", async () => {
    conversation("c1");
    notification();
    const query = Object.getPrototypeOf(state.db.collection("any"));
    const get = vi.spyOn(query, "get");
    await readNotifications();
    const read = get.mock.contexts.map((q: any) => [
      q.name.split("/").pop(),
      q.fields,
    ]);
    expect(read.map(([name]) => name)).not.toContain("memories");
    expect(read.map(([name]) => name)).not.toContain("goals");
    const [, fields] = read.find(([name]) => name === "messages")!;
    expect(fields).toContain("created_at");
    expect(fields).not.toContain("text");
  });

  it.each<[string, unknown, () => void]>([
    ["deleted", ["c1"], () => conversation("c1", { deleted: true })],
    ["marked", ["c1"], () => (conversation("c1"), mark("c1"))],
    ["gone", ["c1"], () => {}],
    ["not a valid id", ["a/b"], () => {}],
    ["not a list", "c1", () => conversation("c1")],
  ])("takes no other one when the linked is %s", async (_c, links, setUp) => {
    notification(links);
    // The next closest conversation is not the one it was sent about.
    conversation("other", { created_at: iso(T0 + 50_000) });
    setUp();
    await expectHidden();
  });

  it("shows the living one of two linked", async () => {
    conversation("c1", { deleted: true });
    conversation("c2");
    notification(["c1", "c2"]);
    expect(await shownIds()).toEqual(["c2"]);
    expect(inflate).toHaveBeenCalledTimes(1);
  });

  it("shows a linked one once that another was merged into", async () => {
    conversation("c1", { deleted: true, sync_merged_into: "c3" });
    conversation("c2");
    conversation("c3");
    notification(["c1", "c2", "c3"]);
    expect(await shownIds()).toEqual(["c3", "c2"]);
  });
});

/** Deletions that touch the conversation c1, seen only on its recording. */
const HIDDEN_CARDS: [string, () => void][] = [
  [
    "a deleted part inside it",
    () => (
      card("c1"),
      recording("rec", {
        claims: [part("c1", 0, 4), part("c1", 6, 10)],
        deleted_spans: [part("gone", 4, 6)],
      })
    ),
  ],
  [
    "a deleted part inside it that is still to be cut",
    () => (
      card("c1"), recording("rec", { send_blocked_spans: [part("gone", 4, 6)] })
    ),
  ],
  [
    "a deleted part that still overlaps its claim",
    () => (
      card("c1"), recording("rec", { deleted_spans: [part("gone", 9, 20)] })
    ),
  ],
  [
    "an erased recording",
    () => (card("c1"), recording("rec", { v3_audio_erased: true })),
  ],
  [
    "a recording waiting for its audio purge",
    () => (card("c1"), recording("rec", { v3_audio_purge_pending: true })),
  ],
  [
    "a recording with a deletion marker",
    () => (card("c1"), recording("rec"), mark("rec")),
  ],
  [
    "a marker on another conversation from the same minutes",
    () => (
      card("c1"),
      recording("rec", { claims: [part("c1", 0, 10), part("gone", 8, 12)] }),
      mark("gone")
    ),
  ],
  [
    "one erased recording out of two",
    () => (
      card("c1", ["rec", "rec2"]),
      recording("rec", { claims: [part("c1", 0, 5)] }),
      recording("rec2", {
        claims: [part("c1", 5, 10)],
        v3_audio_erased: true,
      })
    ),
  ],
  ["a recording that is gone", () => card("c1")],
  [
    "a recording merged into a deleted one",
    () => (
      card("c1"),
      recording("rec", { deleted: true, sync_merged_into: "to", claims: [] }),
      recording("to", { sync_merged_from: ["rec"] }),
      mark("to")
    ),
  ],
  [
    "a recording merged into one that does not list it",
    () => (
      card("c1"),
      recording("rec", { deleted: true, sync_merged_into: "to", claims: [] }),
      recording("to")
    ),
  ],
  [
    "a hole in its claims",
    () => (
      card("c1"),
      recording("rec", { claims: [part("c1", 0, 4), part("c1", 6, 10)] })
    ),
  ],
  [
    "claims that end before it does",
    () => (card("c1"), recording("rec", { claims: [part("c1", 0, 9)] })),
  ],
  [
    "a pause between two recordings and a hole in one of them",
    () => (
      card("c1", ["rec", "rec2"]),
      recording("rec", { claims: [part("c1", 0, 4)] }),
      recording("rec2", { claims: [part("c1", 6, 8), part("c1", 9, 10)] })
    ),
  ],
  ["no claim of its own", () => (card("c1"), recording("rec", { claims: [] }))],
  [
    "a recording that others claim, not it",
    () => (
      card("c1", ["rec", "rec2"]),
      recording("rec"),
      recording("rec2", { claims: [part("c2", 0, 10)] })
    ),
  ],
  [
    "a malformed deleted part",
    () => (card("c1"), recording("rec", { deleted_spans: [{ start: "x" }] })),
  ],
  [
    "a malformed list of recordings",
    () => (card("c1", "rec"), recording("rec")),
  ],
  [
    "no usable times of its own",
    () => (card("c1", ["rec"], { finished_at: null }), recording("rec")),
  ],
  [
    "a recording from before the pairing",
    () => (card("c1"), recording("rec", { pre_pairing_quarantined: true })),
  ],
];

/** The same situations with nothing deleted from the conversation c1. */
const LIVING_CARDS: [string, () => void][] = [
  ["a plain recording", () => (card("c1"), recording("rec"))],
  [
    "a deleted part elsewhere in its recording",
    () => (
      card("c1"),
      recording("rec", {
        claims: [part("c1", 0, 10), part("c2", 12, 60)],
        deleted_spans: [part("gone", 10, 12)],
      })
    ),
  ],
  [
    "a part elsewhere in its recording that is still to be cut",
    () => (
      card("c1"),
      recording("rec", { send_blocked_spans: [part("gone", 10, 12)] })
    ),
  ],
  [
    "a deleted conversation elsewhere in its recording",
    () => (
      card("c1"),
      recording("rec", { claims: [part("c1", 0, 10), part("gone", 10, 12)] }),
      mark("gone")
    ),
  ],
  [
    "a living conversation in the same minutes",
    () => (
      card("c1"),
      recording("rec", {
        claims: [part("c1", 0, 4), part("c2", 4, 6), part("c1", 6, 10)],
      })
    ),
  ],
  [
    "two recordings with a pause between them",
    () => (
      card("c1", ["rec", "rec2"]),
      recording("rec", { claims: [part("c1", 0, 4)] }),
      recording("rec2", { claims: [part("c1", 6, 10)] })
    ),
  ],
  [
    "a recording merged into another",
    () => (
      card("c1"),
      recording("rec", { deleted: true, sync_merged_into: "to", claims: [] }),
      recording("to", {
        sync_merged_from: ["rec"],
        deleted_spans: [part("gone", 20, 21)],
      })
    ),
  ],
];

describe("user-notifications conversations made from recordings", () => {
  describe.each([
    ["matched by time", [] as string[]],
    ["linked from the message", ["c1"]],
  ])("%s", (_name, links) => {
    beforeEach(() => notification(links));

    it.each(HIDDEN_CARDS)("hides one with %s", async (_case, setUp) => {
      setUp();
      await expectHidden();
    });

    it.each(LIVING_CARDS)("still shows one with %s", async (_case, setUp) => {
      setUp();
      const { context } = await readNotifications();
      expect(context).toHaveLength(1);
      expect(context[0]).toMatchObject({ id: "c1", title: "SECRET title" });
    });
  });

  /** One line, in minutes from the start of the conversation. */
  const line = (start: number, end: number) => ({
    transcript_segments_compressed: false,
    transcript_segments: [
      { text: "SECRET words", start: start * 60, end: end * 60 },
    ],
  });

  it("hides one whose line runs into a deleted part after it", async () => {
    notification();
    recording("rec", { deleted_spans: [part("gone", 10, 12)] });
    card("c1", ["rec"], line(9, 10));
    expect(await shownIds()).toEqual(["c1"]);
    card("c1", ["rec"], line(9, 11));
    await expectHidden();
  });
});

it("reads the same from recordings that only the field mask loads", async () => {
  // Fifty newer conversations push the recordings out of the first query.
  const verdicts = async (cases: [string, () => void][]) => {
    const shown: [string, string[]][] = [];
    for (const [name, setUp] of cases) {
      table("conversations").clear();
      table("deleted_conversations").clear();
      setUp();
      for (let i = 0; i < 49; i++) {
        conversation(`later${i}`, { created_at: iso(T0 + (60 + i) * MINUTE) });
      }
      shown.push([name, await shownIds()]);
    }
    return shown;
  };
  notification();
  expect(await verdicts(HIDDEN_CARDS)).toEqual(
    HIDDEN_CARDS.map(([name]) => [name, []])
  );
  expect(await verdicts(LIVING_CARDS)).toEqual(
    LIVING_CARDS.map(([name]) => [name, ["c1"]])
  );
});

describe("user-notifications lines of a conversation from a recording", () => {
  const lines = (transcript_segments: unknown, title = "SECRET title") => ({
    transcript_segments_compressed: false,
    transcript_segments,
    structured: { title, overview: "", action_items: [] },
  });
  const enhanced = { data_protection_level: "enhanced" };
  const cut = { deleted_spans: [part("gone", 20, 21)] };
  beforeEach(() => notification());

  it.each<[string, Record<string, unknown>, Record<string, unknown>]>([
    ["has lost all its lines", lines([]), {}],
    ["has unreadable lines beside a deleted part", enhanced, cut],
    ["has lines without times", lines([{}]), {}],
    [
      "has lost all its lines but keeps notes",
      {
        ...lines([]),
        structured: {
          title: "No speech detected",
          overview: "SECRET overview",
        },
      },
      {},
    ],
    [
      "has a line that runs past its end",
      lines([{ text: "SECRET words", start: 540, end: 700 }]),
      { claims: [part("c1", 0, 10), part("c2", 12, 20)] },
    ],
    [
      "has a line that ends well after its last claim",
      lines([{ text: "SECRET words", start: 540, end: 600.5 }]),
      {},
    ],
    [
      "has a line that begins before it",
      lines([{ text: "SECRET words", start: -5, end: 30 }]),
      {},
    ],
  ])("hides one that %s", async (_case, fields, source) => {
    card("c1", ["rec"], fields);
    recording("rec", source);
    const { body, context } = await readNotifications();
    expect(context).toEqual([]);
    expect(JSON.stringify(body)).not.toContain("SECRET");
  });

  it.each<[string, Record<string, unknown>, Record<string, unknown>]>([
    [
      "whose last line is rounded up",
      lines([{ text: "SECRET words", start: 540, end: 600.009 }]),
      {},
    ],
    ["of silence", lines([], "No speech detected"), cut],
    ["whose lines are encrypted", enhanced, {}],
    ["whose lines are stored elsewhere", lines(undefined), {}],
  ])("still shows one %s", async (_case, fields, source) => {
    card("c1", ["rec"], fields);
    recording("rec", source);
    expect(await shownIds()).toEqual(["c1"]);
  });
});

it("hides one with a line across the pause between its recordings", async () => {
  notification();
  const line = (start: number, end: number) => {
    card("c1", ["rec", "rec2"], {
      transcript_segments_compressed: false,
      transcript_segments: [{ text: "SECRET words", start, end }],
    });
  };
  recording("rec", { claims: [part("c1", 0, 4)] });
  recording("rec2", { claims: [part("c1", 6, 10)] });
  line(200, 240);
  expect(await shownIds()).toEqual(["c1"]);
  line(200, 400);
  expect(await shownIds()).toEqual([]);
});

it("logs no text of a transcript that cannot be parsed", async () => {
  conversation("c1", {
    transcript_segments: zlib.deflateSync(Buffer.from("SECRET words")),
  });
  notification();
  await readNotifications();
  const logged = vi.mocked(console.error).mock.calls;
  expect(logged).toEqual([
    ["Failed to extract transcript_segments:", "SyntaxError"],
  ]);
});

it("leaves out a transcript line that is not one", async () => {
  conversation("c1", {
    transcript_segments_compressed: false,
    transcript_segments: [null, { text: "hello there", is_user: true }],
  });
  notification();
  const { context } = await readNotifications();
  expect(context[0].transcript).toBe("[User]: hello there");
});

describe("user-notifications match by time", () => {
  const near = { created_at: iso(T0 + 50_000) };
  beforeEach(() => notification());

  it("shows a visible conversation behind a hidden nearer one", async () => {
    conversation("gone", { ...near, deleted: true });
    conversation("c1");
    expect(await shownIds()).toEqual(["c1"]);
  });

  it("does not reach outside the window for a visible one", async () => {
    conversation("gone", { ...near, deleted: true });
    conversation("c1", { created_at: iso(T0 - 40 * MINUTE) });
    await expectHidden();
  });

  it("shows the conversation, not a nearer partly deleted recording", async () => {
    card("c1");
    recording("rec", { ...near, deleted_spans: [part("gone", 20, 21)] });
    expect(await shownIds()).toEqual(["c1"]);
  });

  it("shows the conversation, not its nearer recording", async () => {
    card("c1");
    recording("rec", near);
    expect(await shownIds()).toEqual(["c1"]);
  });

  it.each([
    ["when it was loaded", { created_at: iso(T0 - MINUTE) }],
    ["when it is older than the window", { created_at: iso(T0 - 1e9) }],
  ])("follows a merge to the living conversation %s", async (_case, extra) => {
    conversation("old", { ...near, deleted: true, sync_merged_into: "mid" });
    conversation("mid", { deleted: true, sync_merged_into: "c1" });
    conversation("c1", extra);
    expect(await shownIds()).toEqual(["c1"]);
  });

  it.each<[string, () => void]>([
    ["is deleted", () => conversation("to", { deleted: true })],
    ["has a marker", () => (conversation("to"), mark("to"))],
    ["is gone", () => {}],
    [
      "leads back",
      () => conversation("to", { deleted: true, sync_merged_into: "c1" }),
    ],
    [
      "has a deleted part",
      () => conversation("to", { deleted_spans: [claim("gone")] }),
    ],
  ])("hides a conversation merged into one that %s", async (_case, setUp) => {
    conversation("c1", { deleted: true, sync_merged_into: "to" });
    setUp();
    await expectHidden();
  });

  it("hides a merged conversation that has its own marker", async () => {
    conversation("c1", { deleted: true, sync_merged_into: "to" });
    conversation("to", { created_at: iso(T0 - 1e9) });
    mark("c1");
    await expectHidden();
  });
});

describe("user-notifications raw recordings", () => {
  // Its words may be a second copy of audio whose conversation was deleted.
  it.each<[string, Record<string, unknown>]>([
    ["no claims", { claims: [] }],
    ["unset claims", { claims: null }],
    ["a pending plan", { claims: [], v3_pending: true }],
    ["a claim", {}],
  ])("never shows one with %s", async (_case, fields) => {
    recording("rec", { created_at: iso(T0), ...fields });
    notification();
    await expectHidden();
    notification(["rec"]);
    await expectHidden();
  });

  it("shows the conversation that claims a linked one at that time", async () => {
    recording("rec", {
      claims: [part("c0", -30, 0), part("c1", 0, 10), part("c2", 10, 20)],
    });
    for (const id of ["c0", "c1", "c2"])
      conversation(id, { created_at: iso(T0 - 1e9) });
    notification(["rec"]);
    expect(await shownIds()).toEqual(["c1"]);
  });

  it.each<[string, () => void]>([
    ["is deleted", () => conversation("c1", { deleted: true })],
    ["is gone", () => {}],
    [
      "is one of two, and gone",
      () => (
        conversation("c2"),
        recording("rec", { claims: [part("c1", 0, 10), part("c2", -9, 0)] })
      ),
    ],
    [
      "ended long before the message",
      () => (
        conversation("c1"), recording("rec", { claims: [part("c1", -90, -60)] })
      ),
    ],
    [
      "sits beside a deleted part",
      () => (
        conversation("c1"),
        recording("rec", { deleted_spans: [part("gone", 20, 21)] })
      ),
    ],
  ])(
    "shows nothing for a linked one whose claimer %s",
    async (_case, setUp) => {
      recording("rec");
      setUp();
      notification(["rec"]);
      await expectHidden();
    }
  );
});

describe("user-notifications audio from before the pairing", () => {
  const PAIRED = T0 + 120 * MINUTE;
  const untrusted = (start: number) => ({
    capture_time_trust: "untrusted",
    started_at: iso(start),
    finished_at: iso(start + MINUTE),
  });
  const owner = (fields: Record<string, unknown>) =>
    state.db.table("users").set(UID, fields);
  beforeEach(() => notification());

  it.each<[string, Record<string, unknown>]>([
    ["marked", { pre_pairing_quarantined: true }],
    [
      "marked by reason",
      { home_hidden_reason: "pre_account_untrusted_capture" },
    ],
    ["malformed", { pre_pairing_quarantined: "yes" }],
  ])("hides a conversation %s", async (_case, marks) => {
    conversation("c1", marks);
    await expectHidden();
  });

  it.each<[string, () => void]>([
    ["the device", () => owner({ first_device_paired_at: iso(PAIRED) })],
    ["the account", () => owner({ created_at: iso(PAIRED) })],
    ["the sign-up", () => (state.accountCreated = iso(PAIRED))],
    ["an unknown date", () => (state.accountCreated = undefined)],
  ])("hides an untrusted one older than %s", async (_case, setUp) => {
    conversation("c1", untrusted(T0));
    setUp();
    await expectHidden();
  });

  it.each<[string, () => void]>([
    [
      "after the pairing",
      () => (
        conversation("c1", untrusted(PAIRED - 10 * MINUTE)),
        owner({ first_device_paired_at: iso(PAIRED) })
      ),
    ],
    [
      "after its own device was paired",
      () => (
        conversation("c1", { ...untrusted(T0), device_key: "Device-1" }),
        owner({
          created_at: iso(PAIRED),
          paired_pendants: { "device-1": { first_paired_at: iso(T0) } },
        })
      ),
    ],
    [
      "ended by hand",
      () => conversation("c1", { ...untrusted(T0), manual_end: true }),
    ],
    [
      "with a trusted clock",
      () => conversation("c1", { ...untrusted(T0), capture_time_trust: "ok" }),
    ],
  ])("still shows one %s", async (_case, setUp) => {
    setUp();
    expect(await shownIds()).toEqual(["c1"]);
  });
});

/** Run a request whose marks never arrive until its time is up. */
async function withHungReads<T>(collection: string, read: () => Promise<T>) {
  const getAll = state.db.getAll.bind(state.db);
  state.db.getAll = (...args: any[]) =>
    args.some(
      (a) => a instanceof FakeDocRef && a.collectionName.endsWith(collection)
    )
      ? new Promise(() => {})
      : getAll(...args);
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  try {
    const result = read();
    await vi.advanceTimersByTimeAsync(MARK_READ_TIMEOUT_MS);
    return await result;
  } finally {
    vi.useRealTimers();
  }
}

describe("bounded mark reads", () => {
  it("ends a hung read with nothing shown", async () => {
    conversation("c1");
    notification(["c1"]);
    const { body, context } = await withHungReads(
      "deleted_conversations",
      readNotifications
    );
    expect(context).toEqual([]);
    expect(body.partial).toBe(true);
  });

  it("says nothing is missing when every mark was read", async () => {
    conversation("c1");
    notification();
    const { body, context } = await readNotifications();
    expect(context).toHaveLength(1);
    expect(body.partial).toBe(false);
  });

  it("stops at the document limit, after the newer conversations", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    card("c1");
    recording("rec");
    notification();
    // An older one shares its recording with more than a request may read.
    card("busy", ["shared"], { created_at: iso(T0 - 1e9) });
    recording("shared", {
      created_at: iso(T0 - 1e9),
      claims: [
        part("busy", 0, 10),
        ...Array.from({ length: MAX_MARK_DOCUMENTS }, (_, i) =>
          part(`s${i}`, 10, 12)
        ),
      ],
    });
    const getAll = vi.spyOn(state.db, "getAll");
    const { body, context } = await readNotifications();
    expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
    expect(body.partial).toBe(true);
    const documents = getAll.mock.calls
      .flat()
      .filter((ref) => ref instanceof FakeDocRef);
    expect(documents).toHaveLength(MAX_MARK_DOCUMENTS);
    expect(warn.mock.calls).toEqual([
      [
        expect.stringMatching(
          /^Hid content: \d+ deletion marks were not read$/
        ),
      ],
    ]);
  });
});

describe("fair-use classifier output", () => {
  const event = (classifier: unknown) =>
    table("fair_use_events").set("e1", {
      case_ref: "FU-1",
      new_stage: "warning",
      created_at: iso(T0),
      classifier,
    });
  const get = () => adminRequest(firebaseToken("owner"), "GET", "/x");
  const routes: [string, () => Promise<any>][] = [
    [
      "user detail",
      async () => {
        const params = Promise.resolve({ uid: UID });
        const response = await fairUseUserGET(get(), { params });
        return (await response.json()).events[0];
      },
    ],
    [
      "case lookup",
      async () => {
        const params = Promise.resolve({ caseRef: "FU-1" });
        return (await fairUseCaseGET(get(), { params })).json();
      },
    ],
  ];

  describe.each(routes)("%s", (_name, read) => {
    const score = { misuse_score: 0.8, usage_type: "audiobook" };
    it.each<[string, unknown, unknown]>([
      [
        "its text",
        {
          ...score,
          evidence: [
            { conversation_id: "c1", title: "SECRET", reason: "SECRET" },
          ],
          reasoning: "SECRET",
          summary: "SECRET",
        },
        score,
      ],
      ["a malformed output", "SECRET", {}],
      [
        "a usage type the model made up",
        { ...score, usage_type: "SECRET" },
        { ...score, usage_type: "unknown" },
      ],
      ["nothing when there is none", null, null],
    ])("leaves out %s", async (_case, stored, returned) => {
      conversation("c1");
      event(stored);
      const getAll = vi.spyOn(state.db, "getAll");
      const result = await read();
      expect(result.classifier).toEqual(returned);
      expect(result).toMatchObject({ case_ref: "FU-1", new_stage: "warning" });
      expect(JSON.stringify(result)).not.toContain("SECRET");
      expect(getAll).not.toHaveBeenCalled();
    });
  });
});

describe("fair-use state", () => {
  it.each<[unknown, unknown]>([
    ["SECRET words", "unknown"],
    ["free_exhausted", "free_exhausted"],
  ])("returns the usage type %s as %s", async (stored, returned) => {
    table("fair_use_state").set("current", {
      stage: "warning",
      updated_at: iso(T0),
      last_classifier_type: stored,
    });
    const get = () => adminRequest(firebaseToken("owner"), "GET", "/x");
    const params = Promise.resolve({ uid: UID });
    const detail = await (await fairUseUserGET(get(), { params })).json();
    expect(detail.state.last_classifier_type).toBe(returned);
    const { users } = await (await fairUseFlaggedGET(get())).json();
    expect(users[0]).toMatchObject({
      stage: "warning",
      last_classifier_type: returned,
    });
  });
});
