import {
  DeletionMarks,
  flagClear,
  isRecord,
  MAX_MERGE_HOPS,
  micros,
  type Row,
} from "@/lib/deletion-marks";
import { isSafeDocumentId } from "@/lib/firestore-doc-id.mjs";

/**
 * What an owner deleted must not reach staff. Every admin route that returns
 * text from a conversation, a recording, or something derived from one decides
 * here, before it decodes any text. An unreadable mark counts as a deletion.
 *
 * The rules follow `backend/utils/conversations/media_disclosure.py`. Where the
 * backend cuts a conversation down to its remaining lines, this hides it.
 */

type UserRef = FirebaseFirestore.DocumentReference;
type Interval = readonly [start: number, end: number];

export interface VisibleConversation {
  /** The conversation that holds the text now, after any merges. */
  id: string;
  row: Row;
  /** Null for a conversation that was not made from recordings. */
  parts: Parts | null;
}

/** What the recordings behind a conversation say about each minute. */
interface Parts {
  /** What living conversations claim of its time, joined where they touch. */
  living: Interval[];
  /** Whether a part was deleted, always outside the conversation. */
  cut: boolean;
}

const listClear = (value: unknown) =>
  value == null || (Array.isArray(value) && value.length === 0);

/** Where a recording lists its deleted parts: cut out, or waiting to be. */
const CUTS = ["deleted_spans", "send_blocked_spans"] as const;
const uncut = (row: Row) => CUTS.every((field) => listClear(row[field]));

function interval(value: unknown): Interval | null {
  if (!isRecord(value)) return null;
  const start = micros(value.start);
  const end = micros(value.end);
  return start !== null && end !== null && start < end ? [start, end] : null;
}

/** A claim may also be a single instant: one word added on its own. */
function claimInterval(claim: Row): Interval | null {
  const start = micros(claim.start);
  if (start !== null && start === micros(claim.end)) return [start, start];
  return interval(claim);
}

const overlaps = (a: Interval, b: Interval) => a[0] < b[1] && a[1] > b[0];

/** The claims on a recording; null when one does not name a conversation. */
function claimsOf(row: Row): Row[] | null {
  if (row.claims == null) return [];
  if (!Array.isArray(row.claims)) return null;
  const valid = row.claims.every(
    (claim) => isRecord(claim) && isSafeDocumentId(claim.conversation_id)
  );
  return valid ? row.claims : null;
}

/** The recordings a conversation was made from; null when malformed. */
function recordingIds(id: string, row: Row): string[] | null {
  const ids = row.v3_recording_ids;
  if (ids == null) return [];
  if (!Array.isArray(ids)) return null;
  return ids.every((rid) => isSafeDocumentId(rid) && rid !== id)
    ? Array.from(new Set(ids as string[]))
    : null;
}

/**
 * The living row an id leads to. A row merged into another one keeps its id but
 * its text moved, so the target decides. Null when a step is deleted, missing
 * or unreadable. For a recording that a conversation was made from (`source`)
 * the target must also list the merged rows, as the backend requires.
 */
function resolve(
  marks: DeletionMarks,
  id: string,
  source = false
): { id: string; row: Row } | null {
  const merged: string[] = [];
  let current = id;
  for (let hop = 0; hop <= MAX_MERGE_HOPS; hop++) {
    const row = marks.rows.get(current);
    if (
      !row ||
      marks.marked.get(current) !== false ||
      (row.id ?? current) !== current ||
      (row.owner_uid ?? marks.uid) !== marks.uid ||
      !flagClear(row.is_deleted) ||
      !flagClear(row.v3_audio_erased) ||
      !flagClear(row.v3_audio_purge_pending) ||
      !marks.pairingAllows(row)
    ) {
      return null;
    }
    const target = row.sync_merged_into;
    if (target == null) {
      if (!flagClear(row.deleted)) return null;
      if (!source) return { id: current, row };
      const lineage = row.sync_merged_from;
      const listed =
        merged.length === 0 ||
        (Array.isArray(lineage) && merged.every((m) => lineage.includes(m)));
      const usable =
        listed && row.recording === true && !row.v3_claims_transferred_to;
      return usable ? { id: current, row } : null;
    }
    if (
      !isSafeDocumentId(target) ||
      merged.includes(current) ||
      !uncut(row) ||
      (row.deleted !== true && (source || !flagClear(row.deleted))) ||
      (source && (row.v3_claims_transferred_to ?? target) !== target)
    ) {
      return null;
    }
    merged.push(current);
    current = target as string;
  }
  return null;
}

/**
 * The parts of the recordings behind a conversation, when no deleted one
 * touches it. Null when one does, or when that cannot be established: every
 * recording must be readable, and claims of living conversations must cover the
 * whole conversation, because a hole may be an unrecorded deletion.
 */
function partsOf(
  marks: DeletionMarks,
  id: string,
  ids: string[],
  row: Row
): Parts | null {
  const card = interval({ start: row.started_at, end: row.finished_at });
  if (!card) return null;

  const deleted: Interval[] = [];
  const living: Interval[] = [];
  /** From the first to the last claim of this conversation, per recording. */
  const reach: Interval[] = [];
  let pausesProven = true;
  for (const rid of ids) {
    const source = resolve(marks, rid, true);
    const claims = source && claimsOf(source.row);
    if (!source || !claims) return null;
    for (const field of CUTS) {
      const spans = source.row[field] ?? [];
      if (!Array.isArray(spans)) return null;
      for (const span of spans) {
        const part = interval(span);
        if (!part) return null;
        deleted.push(part);
      }
    }
    const own: Interval[] = [];
    for (const claim of claims) {
      const window = claimInterval(claim);
      if (claim.conversation_id === id) {
        if (!window) return null;
        own.push(window);
        continue;
      }
      const marked = marks.marked.get(claim.conversation_id as string);
      if (marked === undefined) return null;
      if (marked) {
        // The marker is written before the span reaches the recording.
        if (!window) return null;
        deleted.push(window);
      } else if (window) {
        living.push(window);
      } else {
        pausesProven = false;
      }
    }
    if (own.length === 0) return null;
    living.push(...own);
    reach.push([
      Math.min(...own.map(([start]) => start)),
      Math.max(...own.map(([, end]) => end)),
    ]);
  }
  if (deleted.some((part) => overlaps(part, card))) return null;

  // Between two recordings there is nothing to claim.
  const isPause = (gap: Interval) =>
    pausesProven &&
    reach.some(([, end]) => end <= gap[0]) &&
    reach.some(([start]) => start >= gap[1]) &&
    !reach.some((window) => overlaps(window, gap));
  const joined: [start: number, end: number][] = [];
  for (const claimed of living.sort((a, b) => a[0] - b[0])) {
    if (claimed[1] <= card[0] || claimed[0] >= card[1]) continue;
    const start = Math.max(claimed[0], card[0]);
    const end = Math.min(claimed[1], card[1]);
    const last = joined[joined.length - 1];
    if (last && start <= last[1]) {
      last[1] = Math.max(last[1], end);
      continue;
    }
    if (last ? !isPause([last[1], start]) : start > card[0]) return null;
    joined.push([start, end]);
  }
  const covered = joined[joined.length - 1]?.[1] === card[1];
  return covered ? { living: joined, cut: deleted.length > 0 } : null;
}

/** The living row behind an id; null when deleted, missing or unclear. */
function clearRow(
  marks: DeletionMarks,
  id: string
): VisibleConversation | null {
  const found = resolve(marks, id);
  if (!found) return null;
  const { row } = found;
  // The title and overview may describe the deleted words, so a row with a
  // deleted part is not shown at all.
  if (!uncut(row)) return null;
  if (!listClear(row.v3_backfill_deleted_copies)) return null;
  const claims = claimsOf(row);
  const clear = claims?.every(
    (claim) =>
      // Beside a claim without bounds the backend records no deleted span
      // (release_claims), so the row cannot tell whether a part was deleted.
      claimInterval(claim) !== null &&
      marks.marked.get(claim.conversation_id as string) === false
  );
  if (!clear) return null;
  const ids = recordingIds(found.id, row);
  if (!ids) return null;
  if (ids.length === 0) return { id: found.id, row, parts: null };
  const parts = partsOf(marks, found.id, ids, row);
  return parts && { id: found.id, row, parts };
}

const isRecording = (row: Row) => !flagClear(row.recording);

/**
 * What staff may see for an id. Never a raw recording: a second copy of the
 * same audio does not say that its words were deleted (`sync_repeats.py`).
 */
function visibleConversation(
  marks: DeletionMarks,
  id: string
): VisibleConversation | null {
  const found = clearRow(marks, id);
  return found && !isRecording(found.row) ? found : null;
}

/** How a notification is matched to the conversation it was sent about. */
export const NEARBY_LEAD_MS = 60_000;
export const NEARBY_WINDOW_MS = 30 * 60_000;

/** Load everything the verdict on these ids depends on. */
async function loadMarks(marks: DeletionMarks) {
  const loaded = Array.from(marks.rows);
  await marks.loadConversations(
    loaded.flatMap(([id, row]) => (row && recordingIds(id, row)) || [])
  );
  await marks.loadMarkers(
    Array.from(marks.rows.values()).flatMap((row) =>
      ((row && claimsOf(row)) || []).map(
        (claim) => claim.conversation_id as string
      )
    )
  );
  await marks.loadPairing();
}

/** A notification: when it was sent and the ids it names, null if malformed. */
export interface SentMessage {
  at: Date;
  links: string[] | null;
}

/** The conversation that claims a recording at the time of a message. */
function claimantAt(
  marks: DeletionMarks,
  recording: Row,
  at: Date
): VisibleConversation | null {
  const time = at.getTime() * 1_000;
  const [latest] = (claimsOf(recording) ?? [])
    .flatMap((claim) => {
      const window = claimInterval(claim);
      return window ? [{ id: claim.conversation_id as string, window }] : [];
    })
    .filter(
      ({ window: [start, end] }) =>
        start <= time + NEARBY_LEAD_MS * 1_000 &&
        time < end + NEARBY_WINDOW_MS * 1_000
    )
    .sort((a, b) => b.window[0] - a.window[0]);
  return latest ? visibleConversation(marks, latest.id) : null;
}

/**
 * What staff may see of the loaded rows, and of the conversations the messages
 * name, which are loaded here. Call it after the rows are read, so a deletion
 * that lands in between is still caught.
 */
export async function readVisibleContent(
  userRef: UserRef,
  loaded: {
    conversations: Map<string, Row>;
    messages: SentMessage[];
  }
) {
  const marks = new DeletionMarks(userRef, loaded.conversations);
  const warnUnread = () => {
    if (marks.unread === 0) return;
    console.warn(`Hid content: ${marks.unread} deletion marks were not read`);
  };
  if (!(await marks.accountOpen())) {
    warnUnread();
    return {
      accountOpen: false,
      conversation: () => null,
      linked: () => null,
      partial: marks.unread > 0,
    };
  }
  const links = loaded.messages.flatMap((message) => message.links ?? []);
  /** The raw recording an id leads to, if it does. */
  const recordingOf = (id: string) => {
    const row = resolve(marks, id)?.row;
    return row && isRecording(row) ? row : null;
  };
  await marks.loadConversations(
    [...Array.from(loaded.conversations.keys()), ...links],
    true
  );
  await marks.loadConversations(
    links.flatMap((id) =>
      (claimsOf(recordingOf(id) ?? {}) ?? []).map(
        (claim) => claim.conversation_id as string
      )
    ),
    true
  );
  await loadMarks(marks);

  warnUnread();
  return {
    accountOpen: true,
    conversation: (id: string) => visibleConversation(marks, id),
    /** The conversation a message names, directly or through a recording. */
    linked: (id: string, at: Date) => {
      const recording = recordingOf(id);
      if (!recording) return visibleConversation(marks, id);
      return clearRow(marks, id) && claimantAt(marks, recording, at);
    },
    /** Whether a limit or a failed read hid something. */
    partial: marks.unread > 0,
  };
}

const isEmpty = (value: unknown) =>
  !value ||
  (Array.isArray(value) && value.length === 0) ||
  (isRecord(value) && Object.keys(value).length === 0);

/** The backend's `recorded_no_speech`: an untouched recording of silence. */
function recordedNoSpeech(row: Row): boolean {
  if (!isRecord(row.structured) || !isEmpty(row.apps_results)) return false;
  const {
    title,
    emoji: _emoji,
    category: _category,
    ...notes
  } = row.structured;
  return title === "No speech detected" && Object.values(notes).every(isEmpty);
}

/** Offsets of lines are rounded, as in the backend. */
const LINE_ROUNDING = 10_000;

/**
 * The last check, on the decoded lines, for a conversation made from
 * recordings. A line outside its claimed time may reach into a deleted part and
 * cannot be cut. One with no lines left may have lost them to a deletion while
 * its title still retells them. Null means the lines could not be read, for
 * example when encrypted: then the conversation is shown only if nothing in its
 * recordings was deleted.
 */
export function linesAreClear(
  { row, parts }: VisibleConversation,
  lines: unknown[] | null
): boolean {
  if (!parts) return true;
  if (lines === null) return !parts.cut;
  if (lines.length === 0) return recordedNoSpeech(row);
  const origin = micros(row.started_at) ?? NaN;
  return lines.every((line) => {
    if (!isRecord(line)) return false;
    const start = origin + Number(line.start ?? NaN) * 1e6;
    const end = origin + Number(line.end ?? NaN) * 1e6;
    return (
      start <= end &&
      parts.living.some(
        ([from, to]) =>
          from - LINE_ROUNDING <= start && end <= to + LINE_ROUNDING
      )
    );
  });
}

const USAGE_TYPES = new Set<unknown>([
  "none",
  "audiobook",
  "podcast",
  "prerecorded",
  "tv_movie",
  "commercial",
  "free_exhausted",
]);
/** A usage type the backend knows. The model could write anything there. */
export const usageType = (value: unknown) =>
  value == null || USAGE_TYPES.has(value) ? value : "unknown";

/**
 * A fair-use event with only the classifier's score and type. The rest is text
 * about the owner's conversations, which may have been deleted since.
 */
export function withoutClassifierText<T extends Row>(event: T): T {
  if (event.classifier == null) return event;
  const { misuse_score, usage_type } = isRecord(event.classifier)
    ? event.classifier
    : ({} as Row);
  return {
    ...event,
    classifier: { misuse_score, usage_type: usageType(usage_type) },
  };
}
