import { isSafeDocumentId } from "@/lib/firestore-doc-id.mjs";

/**
 * What an owner deleted must not reach staff. Every admin route that returns
 * text from a conversation, a recording, or something derived from one decides
 * here, before it decodes any text. An unreadable mark counts as a deletion.
 */

type Row = Record<string, unknown>;
type UserRef = FirebaseFirestore.DocumentReference;

/** The fields that decide visibility, so a check never has to load text. */
const DELETION_FIELDS = [
  "deleted",
  "is_deleted",
  "v3_audio_erased",
  "v3_audio_purge_pending",
  "sync_merged_into",
  "deleted_spans",
  "v3_backfill_deleted_copies",
  "claims",
];

const isRecord = (value: unknown): value is Row =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Only a missing, null or false flag is clear; a malformed one is not. */
const flagClear = (value: unknown) => value == null || value === false;

const listClear = (value: unknown) =>
  value == null || (Array.isArray(value) && value.length === 0);

/**
 * The conversations a row's text belongs to: itself, plus the cards that claim
 * parts of a recording. Null when the row carries, or may carry, a deletion.
 *
 * A row with a deleted part is not shown at all: its title, overview and any
 * segment crossing the cut may still hold the deleted words.
 */
function conversationSources(id: string, row: unknown): string[] | null {
  if (!isSafeDocumentId(id) || !isRecord(row)) return null;
  if (
    !flagClear(row.deleted) ||
    !flagClear(row.is_deleted) ||
    !flagClear(row.v3_audio_erased) ||
    !flagClear(row.v3_audio_purge_pending) ||
    // Absorbed by another conversation, which has its own deletion state.
    row.sync_merged_into != null ||
    !listClear(row.deleted_spans) ||
    !listClear(row.v3_backfill_deleted_copies)
  ) {
    return null;
  }

  const sources = [id];
  if (row.claims == null) return sources;
  if (!Array.isArray(row.claims)) return null;
  for (const claim of row.claims) {
    if (!isRecord(claim) || !isSafeDocumentId(claim.conversation_id)) {
      return null;
    }
    // Beside a claim without bounds the backend records no deleted span
    // (release_claims), so the row cannot tell whether a part was deleted.
    if (claim.start == null || claim.end == null) return null;
    // A card's marker is written before its span reaches the recording.
    sources.push(claim.conversation_id as string);
  }
  return sources;
}

/** The conversations a memory came from; null when it is deleted or unclear. */
function memorySources(memory: Row): string[] | null {
  if (
    !flagClear(memory.deleted) ||
    !flagClear(memory.is_deleted) ||
    memory.deleted_at != null
  ) {
    return null;
  }
  const sources: string[] = [];
  for (const id of [memory.memory_id, memory.conversation_id]) {
    if (id == null || id === "") continue;
    if (!isSafeDocumentId(id)) return null;
    sources.push(id as string);
  }
  for (const references of [memory.evidence, memory.source_refs]) {
    if (references == null) continue;
    if (!Array.isArray(references)) return null;
    for (const reference of references) {
      if (!isRecord(reference)) return null;
      for (const id of [reference.conversation_id, reference.source_id]) {
        if (id == null) continue;
        if (typeof id !== "string") return null;
        // Other source types may use ids that cannot name a conversation.
        if (isSafeDocumentId(id)) sources.push(id);
      }
    }
  }
  return sources;
}

/**
 * The ids proven to have no `deleted_conversations` marker, in one batched
 * read. A failed or incomplete read proves nothing, so those ids are absent.
 */
async function readUnmarkedIds(
  userRef: UserRef,
  ids: Iterable<string>
): Promise<Set<string>> {
  const markers = userRef.collection("deleted_conversations");
  const refs = Array.from(new Set(ids), (id) => markers.doc(id));
  if (refs.length === 0) return new Set();
  try {
    const snapshots = await userRef.firestore.getAll(...refs);
    return new Set(
      snapshots.filter((snap) => snap.exists === false).map((snap) => snap.id)
    );
  } catch (error) {
    console.error("Deletion markers unavailable; hiding content:", error);
    return new Set();
  }
}

/**
 * Which of the loaded conversations and memories staff may see. Call it after
 * the rows are read, so a deletion that lands in between is still caught.
 */
export async function readVisibleContent(
  userRef: UserRef,
  loaded: { conversations: Map<string, unknown>; memories: Map<string, Row> }
): Promise<{ conversations: Set<string>; memories: Set<string> }> {
  const conversations = Array.from(
    loaded.conversations,
    ([id, row]) => [id, conversationSources(id, row)] as const
  );
  const memories = Array.from(
    loaded.memories,
    ([id, row]) => [id, memorySources(row)] as const
  );
  const unmarked = await readUnmarkedIds(
    userRef,
    [...conversations, ...memories].flatMap(([, sources]) => sources ?? [])
  );
  const visible = (rows: (readonly [string, string[] | null])[]) =>
    new Set(
      rows
        .filter(([, sources]) => sources?.every((id) => unmarked.has(id)))
        .map(([id]) => id)
    );
  return { conversations: visible(conversations), memories: visible(memories) };
}

/** The ids that still name an existing conversation with nothing deleted. */
async function readVisibleConversationIds(
  userRef: UserRef,
  ids: Set<string>
): Promise<Set<string>> {
  if (ids.size === 0) return new Set();
  const collection = userRef.collection("conversations");
  try {
    const snapshots = await userRef.firestore.getAll(
      ...Array.from(ids, (id) => collection.doc(id)),
      { fieldMask: DELETION_FIELDS }
    );
    const rows = new Map(
      snapshots
        .filter((snap) => snap.exists)
        .map((snap) => [snap.id, snap.data()] as const)
    );
    const visible = await readVisibleContent(userRef, {
      conversations: rows,
      memories: new Map(),
    });
    return visible.conversations;
  } catch (error) {
    console.error("Conversation marks unavailable; hiding content:", error);
    return new Set();
  }
}

/**
 * Fair-use events keep the classifier's evidence: titles of the owner's
 * conversations, copied when the check ran. Entries whose conversation is
 * deleted, gone or unverifiable are dropped, and so is the free-text
 * `reasoning` written from them. Scores and stages are untouched.
 */
export async function withoutDeletedEvidence<T extends Row>(
  userRef: UserRef,
  events: T[]
): Promise<T[]> {
  const evidenceOf = (event: T): unknown =>
    isRecord(event.classifier) ? event.classifier.evidence : undefined;
  const idOf = (entry: unknown): string | null =>
    isRecord(entry) && isSafeDocumentId(entry.conversation_id)
      ? (entry.conversation_id as string)
      : null;

  const ids = new Set<string>();
  for (const event of events) {
    const evidence = evidenceOf(event);
    for (const entry of Array.isArray(evidence) ? evidence : []) {
      const id = idOf(entry);
      if (id) ids.add(id);
    }
  }
  const visible = await readVisibleConversationIds(userRef, ids);

  return events.map((event) => {
    const evidence = evidenceOf(event);
    if (listClear(evidence)) return event;
    const kept = Array.isArray(evidence)
      ? evidence.filter((entry) => visible.has(idOf(entry) ?? ""))
      : [];
    if (Array.isArray(evidence) && kept.length === evidence.length) {
      return event;
    }
    const { reasoning: _reasoning, ...classifier } = event.classifier as Row;
    return { ...event, classifier: { ...classifier, evidence: kept } };
  });
}
