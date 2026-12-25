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

const UID = "synthetic-user-0001";
const T0 = Date.parse("2026-10-01T12:00:00.000Z");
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
  state.accountCreated = undefined;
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
function notification(memories_id: unknown = []) {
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
  const [{ text, conversation_context: context, ...rest }] = body.notifications;
  // Staff always see that something was sent, when, and by what.
  expect(rest).toEqual({
    id: "m1",
    created_at: iso(T0 + 60_000),
    sender: "ai",
    plugin_id: "mentor",
  });
  return { body, text, context };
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

  it("reads the marks of all rows and memories in a few batches", async () => {
    for (const id of ["c1", "c2", "c3"]) conversation(id);
    table("memories").set("m", { content: "a fact", memory_id: "c4" });
    table("memories").set("n", { content: "a fact", memory_id: "c5" });
    notification();
    const getAll = vi.spyOn(state.db, "getAll");
    await readNotifications();
    // Three markers; two source rows with markers; two statuses per memory.
    expect(getAll.mock.calls.map((refs) => refs.length)).toEqual([3, 5, 5]);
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
  ["no claim of its own", () => (card("c1"), recording("rec", { claims: [] }))],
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
      const { text, context } = await readNotifications();
      expect(context).toHaveLength(1);
      expect(context[0]).toMatchObject({ id: "c1", title: "SECRET title" });
      expect(text).toBe("A notification");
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
    ["has lines without times beside a deleted part", lines([{}]), cut],
  ])("hides one that %s", async (_case, fields, source) => {
    card("c1", ["rec"], fields);
    recording("rec", source);
    const { body, context } = await readNotifications();
    expect(context).toEqual([]);
    expect(JSON.stringify(body)).not.toContain("SECRET");
  });

  it.each<[string, Record<string, unknown>, Record<string, unknown>]>([
    ["of silence", lines([], "No speech detected"), cut],
    ["whose lines are encrypted", enhanced, {}],
    ["whose lines are stored elsewhere", lines(undefined), {}],
  ])("still shows one %s", async (_case, fields, source) => {
    card("c1", ["rec"], fields);
    recording("rec", source);
    expect(await shownIds()).toEqual(["c1"]);
  });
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

  it("shows a recording that has no conversation yet", async () => {
    conversation("c1", { created_at: iso(T0 - MINUTE) });
    recording("rec", { ...near, claims: [] });
    expect(await shownIds()).toEqual(["rec"]);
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

describe("user-notifications text about a linked conversation", () => {
  it.each<[string, unknown, () => void]>([
    ["deleted", ["c1"], () => conversation("c1", { deleted: true })],
    ["marked", ["c1"], () => (conversation("c1"), mark("c1"))],
    ["gone", ["c1"], () => {}],
    [
      "unreadable",
      ["c1"],
      () => (conversation("c1"), failReads("deleted_conversations")),
    ],
    ["not a valid id", ["a/b"], () => {}],
    ["not a list", "c1", () => conversation("c1")],
  ])("is hidden when it is %s", async (_case, links, setUp) => {
    notification(links);
    // The next closest conversation is not what the text is about.
    conversation("other", { created_at: iso(T0 + 50_000) });
    setUp();
    const { text, context } = await readNotifications();
    expect(text).toBe("[not available]");
    expect(context).toEqual([]);
  });

  it("is hidden when one of two is deleted, whose context stays", async () => {
    conversation("c1", { deleted: true });
    conversation("c2");
    notification(["c1", "c2"]);
    const { text, context } = await readNotifications();
    expect(text).toBe("[not available]");
    expect(context.map((c: { id: string }) => c.id)).toEqual(["c2"]);
    expect(inflate).toHaveBeenCalledTimes(1);
  });

  it("is shown when both are living, one of them merged", async () => {
    conversation("c1", { deleted: true, sync_merged_into: "c3" });
    conversation("c2");
    conversation("c3");
    notification(["c1", "c2", "c3"]);
    const { text, context } = await readNotifications();
    expect(text).toBe("A notification");
    expect(context.map((c: { id: string }) => c.id)).toEqual(["c3", "c2"]);
  });
});

describe("user-notifications audio from before the pairing", () => {
  const PAIRED = Date.parse("2026-10-01T14:00:00.000Z");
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
    ["an unknown date", () => {}],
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
  it.each(["deleted_conversations", "memory_historical_overrides"])(
    "ends a hung read of %s with nothing shown",
    async (collection) => {
      conversation("c1");
      notification(["c1"]);
      table("memories").set("m", { content: "SECRET fact", memory_id: "c1" });
      const { body, context } = await withHungReads(
        collection,
        readNotifications
      );
      expect(body.user_context.user_facts).not.toContain("SECRET");
      expect(context).toHaveLength(collection.startsWith("memory") ? 1 : 0);
    }
  );

  it("stops at the document limit and hides what it did not check", async () => {
    conversation("c1");
    notification();
    table("memories").set("m", {
      content: "SECRET fact",
      evidence: Array.from({ length: MAX_MARK_DOCUMENTS }, (_, i) => ({
        source_id: `s${i}`,
      })),
    });
    const getAll = vi.spyOn(state.db, "getAll");
    const { body } = await readNotifications();
    expect(body.user_context.user_facts).not.toContain("SECRET");
    const documents = getAll.mock.calls
      .flat()
      .filter((ref) => ref instanceof FakeDocRef);
    expect(documents).toHaveLength(MAX_MARK_DOCUMENTS);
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
    ["marked hidden", { hidden: true }],
    ["marked suppressed", { suppressed: true }],
    ["from before the pairing", { pre_pairing_quarantined: true }],
    ["from a row flagged deleted", { conversation_id: "flagged" }],
    ["from a partly deleted recording", { conversation_id: "cut" }],
    ["from a conversation a cut runs into", { conversation_id: "c1" }],
    [
      "with one deleted source of two",
      { memory_id: "ok", evidence: [{ conversation_id: "flagged" }] },
    ],
  ])("hides a memory %s", async (_case, fields) => {
    mark("gone");
    conversation("ok");
    conversation("flagged", { deleted: true });
    recording("cut", { deleted_spans: [part("gone", 20, 21)] });
    card("c1");
    recording("rec", { deleted_spans: [part("gone", 9, 12)] });
    table("memories").set("m", { content: "SECRET fact", ...fields });
    table("memories").set("ok", { content: "a kept fact", memory_id: "alive" });
    const text = await facts();
    expect(text).not.toContain("SECRET");
    expect(text).toContain("a kept fact");
  });

  it.each<[string, Record<string, unknown>]>([
    ["with a merged source", { memory_id: "old" }],
    ["whose recording was cut elsewhere", { conversation_id: "c1" }],
    ["with two living sources", { memory_id: "ok", conversation_id: "c1" }],
    ["with clear flags", { hidden: false, suppressed: null }],
    ["from another kind of source", { evidence: [{ source_id: "note-1" }] }],
  ])("still shows a memory %s", async (_case, fields) => {
    conversation("ok");
    conversation("old", { deleted: true, sync_merged_into: "ok" });
    card("c1");
    recording("rec", { deleted_spans: [part("gone", 20, 21)] });
    table("memories").set("m", { content: "a kept fact", ...fields });
    expect(await facts()).toContain("a kept fact");
  });

  it.each<[string, string, Record<string, unknown>, boolean]>([
    [
      "tombstoned",
      "memory_historical_overrides",
      { status: "tombstoned" },
      false,
    ],
    ["hidden", "memory_historical_overrides", { status: "hidden" }, false],
    ["unreadable", "memory_historical_overrides", { status: 7 }, false],
    ["tombstoned", "memory_items", { status: "tombstoned" }, false],
    ["active", "memory_historical_overrides", { status: "active" }, true],
    ["active", "memory_items", { status: "active" }, true],
  ])("follows the status %s in %s", async (_case, store, row, shown) => {
    table(store).set("m", row);
    table("memories").set("m", { content: "SECRET fact" });
    expect((await facts()).includes("SECRET")).toBe(shown);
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
    const readClassifier = async () => {
      const result = await read();
      const { evidence, ...rest } = result.classifier;
      // Its text can quote conversations that the event does not list.
      expect(JSON.stringify(result)).not.toMatch(/reason/);
      expect(rest).toEqual({ misuse_score: 0.8, usage_type: "audiobook" });
      return evidence;
    };
    const expectDropped = async () => {
      const evidence = await readClassifier();
      expect(JSON.stringify(evidence)).not.toContain("SECRET");
      return evidence;
    };
    const shown = (conversation_id: string, title: string) => ({
      conversation_id,
      title,
    });

    it.each<[string, () => void]>([
      ["marked deleted", () => (conversation("c1"), mark("c1"))],
      ["flagged on its row", () => conversation("c1", { deleted: true })],
      ["gone", () => {}],
      [
        "unreadable",
        () => (conversation("c1"), failReads("deleted_conversations")),
      ],
      ["unavailable", () => (conversation("c1"), failReads("/conversations"))],
      [
        "merged into a deleted one",
        () => (
          conversation("c1", { deleted: true, sync_merged_into: "to" }),
          conversation("to", { deleted: true })
        ),
      ],
      [
        "from before the pairing",
        () => conversation("c1", { pre_pairing_quarantined: true }),
      ],
      ...HIDDEN_CARDS.map(([name, setUp]): [string, () => void] => [
        `made from ${name}`,
        setUp,
      ]),
    ])("drops the title of a conversation that is %s", async (_case, setUp) => {
      event([entry("c1", "SECRET title")]);
      setUp();
      expect(await expectDropped()).toEqual([]);
    });

    it.each<[string, () => void]>([
      ["alone", () => conversation("c1")],
      [
        "merged",
        () => (
          conversation("c1", { deleted: true, sync_merged_into: "to" }),
          conversation("to")
        ),
      ],
      ...LIVING_CARDS,
    ])("keeps the title of a living one: %s", async (_case, setUp) => {
      event([entry("c1", "Chapter 1")]);
      setUp();
      expect(await readClassifier()).toEqual([shown("c1", "Chapter 1")]);
    });

    it("keeps the title of a living conversation beside a deleted one", async () => {
      conversation("c1", { deleted: true });
      conversation("c2");
      event([entry("c1", "SECRET title"), entry("c2", "Chapter 2")]);
      expect(await expectDropped()).toEqual([shown("c2", "Chapter 2")]);
    });

    it.each([
      ["without a conversation id", [{ title: "SECRET title" }]],
      ["that is not a list", "SECRET title"],
    ])("drops evidence %s", async (_case, evidence) => {
      event(evidence);
      expect(await expectDropped()).toEqual([]);
    });

    it("drops the reasoning of an event without evidence", async () => {
      event([]);
      expect(await readClassifier()).toEqual([]);
    });

    it("ends a hung read with no titles", async () => {
      conversation("c1");
      event([entry("c1", "SECRET title")]);
      expect(
        await withHungReads("deleted_conversations", expectDropped)
      ).toEqual([]);
    });
  });
});
