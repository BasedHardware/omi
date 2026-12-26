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
import {
  MARK_READ_TIMEOUT_MS,
  MARKERS_COMPLETE_SINCE,
  MAX_MARK_DOCUMENTS,
  MAX_OWNER_MARKERS,
} from "@/lib/deletion-marks";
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

const memory = (id: string, fields: Record<string, unknown>) =>
  table("memories").set(id, { created_at: iso(T0), ...fields });
/** How the backend stores a memory that the owner typed in the app. */
const TYPED = {
  manually_added: true,
  evidence: [{ source_type: "manual", source_id: "external:x" }],
};

let inflate: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  state.db = new FakeFirestore();
  state.db.table("adminData").set("owner", { owner: true });
  state.db.table("users").set(UID, { email: "user@example.com" });
  // An account from after the markers became complete.
  state.accountCreated = iso(MARKERS_COMPLETE_SINCE);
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
    text: "A notification",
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
  const [{ text, conversation_context: context, ...rest }] = body.notifications;
  // Staff always see that something was sent, when, and by what.
  expect(rest).toEqual({
    id: "m1",
    created_at: iso(sentAt),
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
  ["deleted", { deleted: true }],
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

  it("reads the marks of all rows and memories in a few batches", async () => {
    for (const id of ["c1", "c2", "c3"]) conversation(id);
    memory("m", { content: "a fact", ...TYPED });
    memory("n", { content: "a fact", memory_id: "c5" });
    notification();
    const getAll = vi.spyOn(state.db, "getAll");
    await readNotifications();
    // Three markers; the owner; two statuses of the typed memory; the row and
    // the marker behind the other one. A field mask counts as one more.
    expect(getAll.mock.calls.map((refs) => refs.length)).toEqual([3, 2, 3, 3]);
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
    expect((await readNotifications()).text).toBe("[not available]");
  });

  it("shows the conversation that claims a linked one at that time", async () => {
    recording("rec", {
      claims: [part("c0", -30, 0), part("c1", 0, 10), part("c2", 10, 20)],
    });
    for (const id of ["c0", "c1", "c2"])
      conversation(id, { created_at: iso(T0 - 1e9) });
    notification(["rec"]);
    const { text, context } = await readNotifications();
    expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
    expect(text).toBe("A notification");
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
      expect((await readNotifications()).text).toBe("[not available]");
    }
  );
});

/** Fail or hang the queries on one of the owner's collections. */
function breakQueries(collection: string, broken: () => Promise<never>) {
  const query = Object.getPrototypeOf(state.db.collection("any"));
  const get = query.get;
  vi.spyOn(query, "get").mockImplementation(function (this: any) {
    return this.name.endsWith(collection) ? broken() : get.call(this);
  });
}

describe("user-notifications text that may be about a deletion", () => {
  /** A deletion marker; the notification is sent one minute after T0. */
  const markAt = (times: Record<string, unknown>) =>
    table("deleted_conversations").set("gone", times);
  const at = (minutes: number) => new Date(T0 + minutes * MINUTE);
  const DAY = 24 * 60;

  describe.each<[string, string[]]>([
    ["names no conversation", []],
    ["names a living conversation", ["c1"]],
    ["names a recording", ["rec"]],
  ])("of a message that %s", (_name, links) => {
    beforeEach(() => {
      card("c1");
      recording("rec");
      notification(links);
    });

    it("is shown when nothing was deleted", async () => {
      const { text, context, body } = await readNotifications();
      expect(text).toBe("A notification");
      expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
      expect(body.partial).toBe(false);
    });

    it.each<[string, Record<string, unknown>]>([
      ["began just after it", { started_at: at(2) }],
      ["may have, by a wrong clock", { started_at: at(15) }],
      ["began minutes before", { started_at: at(-2) }],
      ["began 41 minutes before", { started_at: at(-40) }],
      ["began weeks before", { started_at: at(-20 * DAY) }],
      [
        "was deleted before it",
        { started_at: at(-3 * DAY), deleted_at: at(-2 * DAY) },
      ],
      [
        "was created before it",
        { started_at: at(2 * DAY), created_at: at(-1) },
      ],
      ["has no start", { created_at: at(DAY), deleted_at: at(DAY) }],
      ["has no usable time", { started_at: null, created_at: "unknown" }],
      ["was merged", { started_at: at(DAY), has_merged_sources: true }],
    ])("is hidden when a deleted one %s", async (_case, times) => {
      markAt(times);
      const { text, context } = await readNotifications();
      expect(text).toBe("[not available]");
      // The living conversation from the same minutes stays.
      expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
    });

    it("is shown when the deleted one began long after it", async () => {
      markAt({
        started_at: at(DAY),
        created_at: at(DAY),
        deleted_at: at(2 * DAY),
      });
      const { text, body } = await readNotifications();
      expect(text).toBe("A notification");
      expect(body.partial).toBe(false);
    });

    it.each<[string, Record<string, unknown>]>([
      ["was deleted", { deleted: true }],
      ["lost a part", { deleted_spans: [part("gone", -9, -5)] }],
      ["is to lose a part", { send_blocked_spans: [part("gone", -9, -5)] }],
    ])("is hidden when a row says it %s, without marker", async (_c, marks) => {
      conversation("c0", { started_at: iso(T0 - DAY * MINUTE), ...marks });
      expect((await readNotifications()).text).toBe("[not available]");
    });

    it.each<[string, () => void]>([
      [
        "a conversation was merged into",
        () =>
          conversation("c0", { deleted: true, sync_merged_into: "vanished" }),
      ],
      ["a memory names", () => memory("m", { memory_id: "vanished" })],
      ["a newer memory names", () => memory("m", { conversation_id: "gone" })],
      [
        "another conversation was made from",
        () => card("c0", ["vanished"], { created_at: iso(T0 - DAY * MINUTE) }),
      ],
    ])("is hidden when one that %s left no trace", async (_case, setUp) => {
      setUp();
      const { text, context, body } = await readNotifications();
      expect(text).toBe("[not available]");
      expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
      expect(body.partial).toBe(false);
    });

    it("is shown when a memory names a living one", async () => {
      memory("m", { memory_id: "c1", conversation_id: "c1" });
      memory("n", { memory_id: "n", conversation_id: null });
      expect((await readNotifications()).text).toBe("A notification");
    });

    it.each<[string, () => void]>([
      [
        "by Auth",
        () => (state.accountCreated = iso(MARKERS_COMPLETE_SINCE - 1_000)),
      ],
      [
        "by its row",
        () =>
          state.db
            .table("users")
            .set(UID, { created_at: iso(MARKERS_COMPLETE_SINCE - 1) }),
      ],
      ["at an unknown time", () => (state.accountCreated = undefined)],
    ])("is hidden for an account made earlier, %s", async (_case, setUp) => {
      setUp();
      const { text, context } = await readNotifications();
      expect(text).toBe("[not available]");
      expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
    });

    it("is hidden when the owner has no row", async () => {
      state.db.table("users").delete(UID);
      const { text, context } = await readNotifications();
      expect(text).toBe("[not available]");
      expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
    });

    it("is hidden when there are too many markers to read", async () => {
      for (let i = 0; i < MAX_OWNER_MARKERS; i++)
        table("deleted_conversations").set(`g${i}`, { started_at: at(DAY) });
      const { text, body } = await readNotifications();
      expect(text).toBe("[not available]");
      expect(body.partial).toBe(true);
    });

    it("is hidden when the markers cannot be queried", async () => {
      breakQueries("deleted_conversations", () =>
        Promise.reject(new Error("synthetic query failure"))
      );
      const { text, body } = await readNotifications();
      expect(text).toBe("[not available]");
      expect(body.partial).toBe(true);
    });
  });

  it.each<[string, number, string]>([
    ["hidden before", -1, "[not available]"],
    ["shown from", 0, "A notification"],
  ])("is %s the time markers became complete", async (_case, ms, shown) => {
    const sentAt = MARKERS_COMPLETE_SINCE + ms;
    notification([], sentAt);
    expect((await readNotifications(sentAt)).text).toBe(shown);
  });

  it("is hidden when the message has no time", async () => {
    notification();
    table("messages").get("m1")!.created_at = null;
    const response = await userNotificationsGET(
      adminRequest(firebaseToken("owner"), "GET", `/x?uid=${UID}`)
    );
    const [message] = (await response.json()).notifications;
    expect(message.text).toBe("[not available]");
  });
});

describe("user-notifications goals", () => {
  it.each(["ai_suggested", "imported", "user", undefined])(
    "never returns the text of a goal with source %s",
    async (source) => {
      notification();
      conversation("c1");
      table("goals").set("g", {
        is_active: true,
        source,
        title: "SECRET goal",
        description: "SECRET description",
        checkpoints: [{ title: "SECRET step" }],
      });
      const { body, text, context } = await readNotifications();
      expect(body.user_context.goals).toBe("[not available]");
      // The rest of the page is still there.
      expect(text).toBe("A notification");
      expect(context).toHaveLength(1);
    }
  );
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
  it.each(["deleted_conversations", "memory_historical_overrides"])(
    "ends a hung read of %s with nothing shown",
    async (collection) => {
      conversation("c1");
      notification(["c1"]);
      memory("m", { content: "SECRET fact", ...TYPED });
      const { body, context, text } = await withHungReads(
        collection,
        readNotifications
      );
      expect(body.user_context.user_facts).not.toContain("SECRET");
      expect(context).toHaveLength(collection.startsWith("memory") ? 1 : 0);
      expect(text).toBe("[not available]");
      expect(body.partial).toBe(true);
    }
  );

  it("ends a hung marker query with the text hidden", async () => {
    notification();
    breakQueries("deleted_conversations", () => new Promise(() => {}));
    const { text, body } = await withHungReads("none", readNotifications);
    expect(text).toBe("[not available]");
    expect(body.partial).toBe(true);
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
    memory("m", { content: "SECRET fact", ...TYPED });
    const getAll = vi.spyOn(state.db, "getAll");
    const { body, context, text } = await readNotifications();
    expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
    expect(text).toBe("[not available]");
    expect(body.user_context.user_facts).not.toContain("SECRET");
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

  it("keeps the conversation when one behind a memory cannot be read", async () => {
    card("c1");
    recording("rec");
    notification();
    memory("m", { content: "a fact", memory_id: "broken" });
    const getAll = state.db.getAll.bind(state.db);
    state.db.getAll = async (...args: any[]) => {
      if (args.some((ref) => ref.id === "broken"))
        throw new Error("synthetic read failure");
      return getAll(...args);
    };
    const { body, context, text } = await readNotifications();
    expect(context.map((c: { id: string }) => c.id)).toEqual(["c1"]);
    expect(text).toBe("[not available]");
    expect(body.partial).toBe(true);
  });
});

describe("user-notifications memories", () => {
  beforeEach(() => {
    notification();
    conversation("ok");
  });

  const facts = async () =>
    (await readNotifications()).body.user_context.user_facts as string;

  it.each<[string, Record<string, unknown>]>([
    // The AI may have put another conversation's text into any of these.
    ["the AI made from a living conversation", { memory_id: "ok" }],
    [
      "the AI made, with evidence from a living one",
      { evidence: [{ source_type: "conversation", source_id: "ok" }] },
    ],
    ["that names no source", {}],
    ["from another tool", { evidence: [{ source_id: "external:m" }] }],
    [
      "that another tool calls typed",
      { manually_added: true, evidence: [{ source_type: "developer_api" }] },
    ],
    ["called typed without evidence", { manually_added: true }],
    [
      "called typed with an empty evidence list",
      { manually_added: true, evidence: [] },
    ],
    [
      "called typed with malformed evidence",
      { manually_added: true, evidence: "manual" },
    ],
    [
      "typed in part",
      { ...TYPED, evidence: [...TYPED.evidence, { source_id: "ok" }] },
    ],
    [
      "typed, with evidence from a conversation",
      { ...TYPED, evidence: [{ ...TYPED.evidence[0], conversation_id: "ok" }] },
    ],
    ["typed, but linked to a conversation", { ...TYPED, memory_id: "ok" }],
    ["typed, with a newer link", { ...TYPED, conversation_id: "ok" }],
    ["typed, with a malformed link", { ...TYPED, conversation_id: 7 }],
    [
      "typed, that names one in source_refs",
      { ...TYPED, source_refs: [{ source_id: "ok" }] },
    ],
    ["flagged deleted", { ...TYPED, deleted: true }],
    ["with a malformed deleted flag", { ...TYPED, deleted: "yes" }],
    ["flagged is_deleted", { ...TYPED, is_deleted: true }],
    ["with a time of deletion", { ...TYPED, deleted_at: iso(T0) }],
    ["marked hidden", { ...TYPED, hidden: true }],
    ["marked suppressed", { ...TYPED, suppressed: true }],
    ["from before the pairing", { ...TYPED, pre_pairing_quarantined: true }],
  ])("hides a memory %s", async (_case, fields) => {
    memory("m", { content: "SECRET fact", ...fields });
    memory("kept", { content: "a kept fact", ...TYPED });
    const text = await facts();
    expect(text).not.toContain("SECRET");
    expect(text).toContain("a kept fact");
  });

  it.each<[string, Record<string, unknown>]>([
    ["the owner typed", {}],
    ["that repeats its own id", { memory_id: "m", conversation_id: "" }],
    [
      "with clear flags and lists",
      { deleted: false, hidden: false, suppressed: null, source_refs: [] },
    ],
    ["without a time", { created_at: null }],
  ])("still shows a typed memory %s", async (_case, fields) => {
    memory("m", { content: "a kept fact", ...TYPED, ...fields });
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
    memory("m", { content: "SECRET fact", ...TYPED });
    expect((await facts()).includes("SECRET")).toBe(shown);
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
