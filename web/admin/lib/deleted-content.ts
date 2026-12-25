import {
  beganAt,
  DeletionMarks,
  flagClear,
  isPrePairing,
  isRecord,
  MARKERS_COMPLETE_SINCE,
  MAX_MERGE_HOPS,
  micros,
  SKEW_MARGIN,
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
  /** Deleted parts of its recordings, all outside the conversation. */
  deletedParts: Interval[];
}

const listClear = (value: unknown) =>
  value == null || (Array.isArray(value) && value.length === 0);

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
      !listClear(row.deleted_spans) ||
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
 * The deleted parts of the recordings behind a conversation, when none of them
 * touches it. Null when one does, or when that cannot be established: every
 * recording must be readable, and claims of living conversations must cover the
 * whole conversation, because a hole may be an unrecorded deletion.
 */
function partsDeletedElsewhere(
  marks: DeletionMarks,
  id: string,
  row: Row
): Interval[] | null {
  const ids = recordingIds(id, row);
  if (!ids) return null;
  if (ids.length === 0) return [];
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
    const spans = source.row.deleted_spans ?? [];
    if (!Array.isArray(spans)) return null;
    for (const span of spans) {
      const part = interval(span);
      if (!part) return null;
      deleted.push(part);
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
  let covered: number | null = null;
  for (const [start, end] of living.sort((a, b) => a[0] - b[0])) {
    if (end <= card[0] || start >= card[1]) continue;
    if (covered === null ? start > card[0] : start > covered) {
      if (covered === null || !isPause([covered, start])) return null;
    }
    covered = Math.max(covered ?? end, end);
  }
  return covered !== null && covered >= card[1] ? deleted : null;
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
  if (!listClear(row.deleted_spans)) return null;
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
  const deletedParts = partsDeletedElsewhere(marks, found.id, row);
  return deletedParts && { id: found.id, row, deletedParts };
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

/** Whether a row itself says that its conversation, or a part, was deleted. */
const showsDeletion = (row: Row) =>
  (!flagClear(row.deleted) && row.sync_merged_into == null) ||
  !flagClear(row.is_deleted) ||
  !flagClear(row.v3_audio_erased) ||
  !flagClear(row.v3_audio_purge_pending) ||
  !listClear(row.deleted_spans) ||
  !listClear(row.v3_backfill_deleted_copies);

/**
 * Whether the owner typed a memory. `manually_added` alone does not say so: the
 * developer API and the MCP server set it on what other AI tools write.
 */
const isTyped = (memory: Row) =>
  memory.manually_added === true &&
  Array.isArray(memory.evidence) &&
  memory.evidence.length > 0 &&
  memory.evidence.every(
    (entry) => isRecord(entry) && entry.source_type === "manual"
  );

/**
 * While this ran on any server, a new memory could take in the text of an older
 * one and name only its own conversation: from the change that began it until the
 * last server had the change that ended it, with a day to spare on both sides.
 */
export const MEMORIES_TOOK_IN_OTHERS = [
  Date.UTC(2026, 0, 8),
  Date.UTC(2026, 8, 1),
] as const;

function mayHaveTakenInAnother(memory: Row): boolean {
  const created = micros(memory.created_at);
  const [from, until] = MEMORIES_TOOK_IN_OTHERS;
  return created === null || (created >= from * 1e3 && created < until * 1e3);
}

/**
 * The conversations a memory came from; null when it is hidden or unclear. AI
 * text without any source is unclear, because it may retell a deleted one, and
 * so is text that may come from more conversations than it names.
 */
function memorySources(ownId: string, memory: Row): string[] | null {
  if (
    !flagClear(memory.deleted) ||
    !flagClear(memory.is_deleted) ||
    !flagClear(memory.hidden) ||
    !flagClear(memory.suppressed) ||
    isPrePairing(memory) ||
    memory.deleted_at != null
  ) {
    return null;
  }
  const typed = isTyped(memory);
  if (!typed && mayHaveTakenInAnother(memory)) return null;
  const sources: string[] = [];
  for (const id of [memory.memory_id, memory.conversation_id]) {
    // Newer rows repeat their own id in memory_id.
    if (id == null || id === "" || id === ownId) continue;
    if (!isSafeDocumentId(id)) return null;
    sources.push(id as string);
  }
  for (const references of [memory.evidence, memory.source_refs]) {
    if (references == null) continue;
    if (!Array.isArray(references)) return null;
    for (const reference of references) {
      if (!isRecord(reference)) return null;
      const ids = [
        reference.conversation_id,
        typed ? null : reference.source_id,
      ].filter((id) => id != null);
      if (!ids.every(isSafeDocumentId)) return null;
      if (ids.length === 0 && !typed) return null;
      sources.push(...(ids as string[]));
    }
  }
  return typed || sources.length > 0 ? sources : null;
}

/**
 * The memories whose status the owner's newer memory store leaves active. It
 * can tombstone or hide an old memory without touching the old row.
 */
async function activeMemories(
  userRef: UserRef,
  marks: DeletionMarks,
  ids: string[]
): Promise<Set<string>> {
  const snapshots = await marks.getAll(
    ids.flatMap((id) => [
      userRef.collection("memory_items").doc(id),
      userRef.collection("memory_historical_overrides").doc(id),
    ]),
    ["status", "suppression"]
  );
  const active = (snap: FirebaseFirestore.DocumentSnapshot | undefined) => {
    if (!snap) return false;
    if (snap.exists === false) return true;
    const row = snap.data();
    return (row?.status || row?.suppression) === "active";
  };
  return new Set(
    ids.filter(
      (_, i) => active(snapshots?.[2 * i]) && active(snapshots?.[2 * i + 1])
    )
  );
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
    memories: Map<string, Row>;
  }
) {
  const marks = new DeletionMarks(userRef, loaded.conversations);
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

  let firstDeletion = await marks.firstDeletion();
  // A linked conversation that is gone without a marker: deleted, nobody knows when.
  if (links.some((id) => !marks.rows.get(id) && !marks.marked.get(id))) {
    firstDeletion = -Infinity;
  }

  // Last, so that an account with many memories cannot use up the limits first.
  const candidates = Array.from(loaded.memories).flatMap(([id, row]) => {
    const sources = memorySources(id, row);
    return sources && isSafeDocumentId(id) ? [{ id, sources }] : [];
  });
  const active = await activeMemories(
    userRef,
    marks,
    candidates.map(({ id }) => id)
  );
  const memories = candidates.filter(({ id }) => active.has(id));
  await marks.loadConversations(memories.flatMap(({ sources }) => sources));
  await loadMarks(marks);
  for (const row of Array.from(marks.rows.values())) {
    if (row && showsDeletion(row)) {
      firstDeletion = Math.min(firstDeletion, beganAt(row));
    }
  }

  if (marks.unread > 0) {
    console.warn(`Hid content: ${marks.unread} deletion marks were not read`);
  }
  return {
    conversation: (id: string) => visibleConversation(marks, id),
    /** The conversation a message names, directly or through a recording. */
    linked: (id: string, at: Date) => {
      const recording = recordingOf(id);
      if (!recording) return visibleConversation(marks, id);
      return clearRow(marks, id) && claimantAt(marks, recording, at);
    },
    /**
     * Whether a message may be about a deleted conversation. It may retell any
     * earlier one, whatever it links to, so only a conversation that began
     * after the message is ruled out.
     */
    mayRetellDeleted: ({ at }: SentMessage) => {
      const sent = at.getTime();
      return !(
        sent >= MARKERS_COMPLETE_SINCE &&
        sent * 1_000 + SKEW_MARGIN < firstDeletion
      );
    },
    memories: new Set(
      memories
        .filter(({ sources }) =>
          sources.every((id) => visibleConversation(marks, id) !== null)
        )
        .map(({ id }) => id)
    ),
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

/**
 * The last check, on the decoded lines, for a conversation made from
 * recordings. A line that reaches into a deleted part cannot be cut. One with
 * no lines left may have lost them to a deletion while its title still retells
 * them. Null means the lines could not be read, for example when encrypted:
 * then the conversation is shown only if nothing in its recordings was deleted.
 */
export function linesAreClear(
  { id, row, deletedParts }: VisibleConversation,
  lines: unknown[] | null
): boolean {
  if (recordingIds(id, row)?.length === 0) return true;
  if (lines === null) return deletedParts.length === 0;
  if (lines.length === 0) return recordedNoSpeech(row);
  if (deletedParts.length === 0) return true;
  const origin = micros(row.started_at) ?? NaN;
  return lines.every((line) => {
    const start = isRecord(line) ? Number(line.start ?? NaN) : NaN;
    const end = isRecord(line) ? Number(line.end ?? NaN) : NaN;
    if (!(start <= end)) return false;
    const spoken: Interval = [origin + start * 1e6, origin + end * 1e6];
    return !deletedParts.some((part) => overlaps(part, spoken));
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
