import { createHash } from "node:crypto";
import { getAdminAuth } from "@/lib/firebase/admin";
import { isSafeDocumentId } from "@/lib/firestore-doc-id.mjs";

/**
 * Bounded reads of the marks that say what an owner deleted. Anything that was
 * not read (error, timeout, over the limit) stays unknown, and the callers in
 * `deleted-content.ts` treat unknown as deleted.
 */

export type Row = Record<string, unknown>;
type UserRef = FirebaseFirestore.DocumentReference;
type DocRef = FirebaseFirestore.DocumentReference;

/** One budget for all mark reads of a request, so a hung read ends the wait. */
export const MARK_READ_TIMEOUT_MS = 8_000;
/** The most documents one request reads for marks. */
export const MAX_MARK_DOCUMENTS = 10_000;
/** The most deletion markers of one owner that are read to date the first. */
export const MAX_OWNER_MARKERS = 200;
/**
 * The backend starts trusting the markers at the same moment
 * (`missing_target_placement_guard.py`). For an older account they prove nothing.
 */
export const MARKERS_COMPLETE_SINCE = Date.UTC(2026, 9, 10, 3, 3, 9);
/** The longest merge chain followed, as in the backend. */
export const MAX_MERGE_HOPS = 16;

/** The fields that decide visibility, so a check never has to load text. */
const MARK_FIELDS = [
  "id",
  "owner_uid",
  "recording",
  "deleted",
  "is_deleted",
  "v3_audio_erased",
  "v3_audio_purge_pending",
  "v3_claims_transferred_to",
  "v3_backfill_deleted_copies",
  "v3_recording_ids",
  "sync_merged_into",
  "sync_merged_from",
  "claims",
  "deleted_spans",
  "send_blocked_spans",
  "pre_pairing_quarantined",
  "home_hidden_reason",
  "capture_time_trust",
  "manual_end",
  "client_device_id",
  "device_key",
  "capture_device_key",
  "started_at",
  "finished_at",
];
/** On the owner: when they last deleted all their imports. */
const IMPORTS_DELETED = "limitless_imports_deleted_at";
const PAIRING_FIELDS = [
  "paired_pendants",
  "first_device_paired_at",
  "first_pairing_seen_at",
  "created_at",
];

export const isRecord = (value: unknown): value is Row =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Only a missing, null or false flag is clear; a malformed one is not. */
export const flagClear = (value: unknown) => value == null || value === false;

/** Microseconds since the epoch, Firestore's precision; null when unreadable. */
export function micros(value: unknown): number | null {
  let result = NaN;
  if (value instanceof Date) {
    result = value.getTime() * 1_000;
  } else if (typeof value === "string") {
    const text = value.trim();
    // Like the backend, a time without an offset is UTC.
    const zoned = /(Z|[+-]\d\d:?\d\d)$/i.test(text) ? text : `${text}Z`;
    const belowMs = /\.\d{3}(\d{1,3})/.exec(text)?.[1] ?? "";
    result = Date.parse(zoned) * 1_000 + Number(belowMs.padEnd(3, "0"));
  } else if (typeof value === "number") {
    result = value > 0 ? value * 1_000_000 : NaN;
  } else if (
    isRecord(value) &&
    typeof value.seconds === "number" &&
    typeof value.nanoseconds === "number"
  ) {
    result = value.seconds * 1_000_000 + Math.floor(value.nanoseconds / 1_000);
  }
  return Number.isFinite(result) ? result : null;
}

const isUntrusted = (row: Row) =>
  row.capture_time_trust === "untrusted" && !row.manual_end;

/** How far a device clock may be off, as in the backend. */
export const SKEW_MARGIN = 15 * 60 * 1_000_000;

/** The earliest a row's conversation may have begun; -Infinity if unknown. */
export function beganAt(row: Row): number {
  const started = micros(row.started_at);
  // The times of a merged conversation come from only one of its sources.
  if (started === null || !flagClear(row.has_merged_sources)) return -Infinity;
  return Math.min(
    started,
    micros(row.created_at) ?? started,
    micros(row.deleted_at) ?? started
  );
}

export class DeletionMarks {
  /** Loaded conversation rows; null means the row does not exist. */
  readonly rows = new Map<string, Row | null>();
  /** Whether an id has a deletion marker; absent means it was not read. */
  readonly marked = new Map<string, boolean>();
  private owner: Row | null | undefined;
  /** When Auth made the account; undefined until read, null when unreadable. */
  private accountCreated: number | null | undefined;
  private budget = MAX_MARK_DOCUMENTS;
  private readonly deadline = Date.now() + MARK_READ_TIMEOUT_MS;
  /** How many documents were not read, over the limit, too late or failed. */
  unread = 0;

  constructor(
    private readonly userRef: UserRef,
    loaded: Map<string, Row> = new Map()
  ) {
    loaded.forEach((row, id) => this.rows.set(id, row));
  }

  get uid() {
    return this.userRef.id;
  }

  /** Take up to `documents` from what this request may still read. */
  private spend(documents: number): number {
    const granted = Math.min(documents, this.budget);
    this.budget -= granted;
    this.unread += documents - granted;
    return granted;
  }

  private within<T>(work: () => Promise<T>): Promise<T> {
    const left = this.deadline - Date.now();
    if (left <= 0) return Promise.reject(new Error("Mark reads timed out"));
    let timer: ReturnType<typeof setTimeout> | undefined;
    const expired = new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new Error("Mark read timed out")), left);
    });
    return Promise.race([work(), expired]).finally(() => clearTimeout(timer));
  }

  /** One batched read, in the order of `refs`; null when it proves nothing. */
  async getAll(refs: DocRef[], fieldMask?: string[]) {
    const batch = refs.slice(0, this.spend(refs.length));
    if (batch.length === 0) return [];
    try {
      const snapshots = await this.within(() =>
        fieldMask
          ? this.userRef.firestore.getAll(...batch, { fieldMask })
          : this.userRef.firestore.getAll(...batch)
      );
      const complete =
        snapshots.length === batch.length &&
        snapshots.every((snap, i) => snap.id === batch[i].id);
      if (!complete) throw new Error("Incomplete batch");
      return snapshots;
    } catch {
      this.unread += batch.length;
      return null;
    }
  }

  /** Load rows and markers together, then the rows they were merged into. */
  async loadConversations(ids: Iterable<string>, withText = false) {
    const conversations = this.userRef.collection("conversations");
    let next = Array.from(ids);
    for (let hop = 0; hop <= MAX_MERGE_HOPS && next.length > 0; hop++) {
      const wanted = Array.from(new Set(next)).filter(isSafeDocumentId);
      const rowIds = wanted.filter((id) => !this.rows.has(id));
      const markerIds = wanted.filter((id) => !this.marked.has(id));
      const snapshots = await this.getAll(
        [
          ...rowIds.map((id) => conversations.doc(id)),
          ...markerIds.map((id) => this.marker(id)),
        ],
        withText ? undefined : MARK_FIELDS
      );
      if (!snapshots) return;
      snapshots.forEach((snap, i) => {
        if (i < rowIds.length) {
          this.rows.set(rowIds[i], snap.exists ? snap.data()! : null);
        } else {
          this.marked.set(markerIds[i - rowIds.length], snap.exists !== false);
        }
      });
      next = wanted.flatMap((id) => {
        const target = this.rows.get(id)?.sync_merged_into;
        return isSafeDocumentId(target) && !this.marked.has(target as string)
          ? [target as string]
          : [];
      });
    }
  }

  async loadMarkers(ids: Iterable<string>) {
    const wanted = Array.from(new Set(ids)).filter(
      (id) => !this.marked.has(id)
    );
    const snapshots = await this.getAll(
      wanted.map((id) => this.marker(id)),
      ["conversation_id"]
    );
    snapshots?.forEach((snap, i) =>
      this.marked.set(wanted[i], snap.exists !== false)
    );
  }

  private marker(id: string) {
    return this.userRef.collection("deleted_conversations").doc(id);
  }

  /**
   * When the first conversation the owner deleted began: Infinity if there is no
   * trace of a deletion, -Infinity when the time cannot be established.
   */
  async firstDeletion(): Promise<number> {
    const owner = await this.getAll(
      [this.userRef],
      [IMPORTS_DELETED, "created_at"]
    );
    const row = owner?.[0]?.data();
    if (!row || row[IMPORTS_DELETED] != null) return -Infinity;
    const created = await this.loadAccountCreated();
    if (
      created === null ||
      Math.min(created, micros(row.created_at) ?? created) <
        MARKERS_COMPLETE_SINCE * 1_000
    ) {
      return -Infinity;
    }
    if (this.spend(MAX_OWNER_MARKERS) < MAX_OWNER_MARKERS) return -Infinity;
    try {
      const { docs } = await this.within(() =>
        this.userRef
          .collection("deleted_conversations")
          .limit(MAX_OWNER_MARKERS)
          .get()
      );
      if (docs.length >= MAX_OWNER_MARKERS) throw new Error("Too many markers");
      return Math.min(...docs.map((doc) => beganAt(doc.data())));
    } catch {
      this.unread += 1;
      return -Infinity;
    }
  }

  private async loadAccountCreated(): Promise<number | null> {
    if (this.accountCreated !== undefined) return this.accountCreated;
    this.accountCreated = null;
    try {
      const account = await this.within(() => getAdminAuth().getUser(this.uid));
      this.accountCreated = micros(new Date(account.metadata.creationTime));
    } catch {
      this.unread += 1;
    }
    return this.accountCreated;
  }

  /** What dates the owner's first device, read only when a row needs it. */
  async loadPairing() {
    if (this.owner !== undefined) return;
    const needed = Array.from(this.rows.values()).some(
      (row) => row && isUntrusted(row)
    );
    if (!needed) return;
    const snapshots = await this.getAll([this.userRef], PAIRING_FIELDS);
    if (!snapshots?.length) return;
    this.owner = snapshots[0].data() ?? null;
    if (this.pairedAt({}) === null) await this.loadAccountCreated();
  }

  /** The backend's `resolve_pairing_anchor`. */
  private pairedAt(row: Row): number | null {
    const owner = this.owner;
    if (owner === undefined) return null;
    const paired = owner?.paired_pendants;
    const pendants = isRecord(paired) ? paired : {};
    const earliest = (entries: unknown[], ...more: unknown[]) => {
      const dates = [
        ...entries.map((entry) =>
          isRecord(entry) ? micros(entry.first_paired_at) : null
        ),
        ...more.map(micros),
      ].filter((date): date is number => date !== null);
      return dates.length > 0 ? Math.min(...dates) : null;
    };
    const ownDevice = [
      row.client_device_id,
      row.device_key,
      row.capture_device_key,
    ]
      .filter((key): key is string => typeof key === "string" && !!key.trim())
      .flatMap((key) => {
        const raw = key.trim();
        const lower = raw.toLowerCase();
        const hash = createHash("sha256").update(lower).digest("hex");
        return [pendants[hash.slice(0, 32)], pendants[lower], pendants[raw]];
      });
    return (
      earliest(ownDevice) ??
      earliest(Object.values(pendants), owner?.first_device_paired_at) ??
      micros(owner?.first_pairing_seen_at) ??
      micros(owner?.created_at) ??
      this.accountCreated ??
      null
    );
  }

  /** The backend's `pairing_allows`: false for audio from before the pairing. */
  pairingAllows(row: Row): boolean {
    if (isPrePairing(row)) return false;
    if (!isUntrusted(row)) return true;
    const anchor = this.pairedAt(row);
    const bounds = [micros(row.started_at), micros(row.finished_at)].filter(
      (bound): bound is number => bound !== null
    );
    return (
      anchor !== null &&
      bounds.length > 0 &&
      Math.min(...bounds) >= anchor - SKEW_MARGIN
    );
  }
}

/** Audio captured before the owner paired the device; held back everywhere. */
export const isPrePairing = (row: Row) =>
  !flagClear(row.pre_pairing_quarantined) ||
  row.home_hidden_reason === "pre_account_untrusted_capture";
