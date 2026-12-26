# Conversation Sync (screen sessions → Omi cloud)

How the Windows app gets screen-session (mic + system audio) conversations into
the Omi cloud without touching backend code. Client-only; the design was settled
by live-prod experiments on 2026-07-10 — the "prod facts" below are verified
behavior, not assumptions.

## Why not /v4/listen for screen sessions

- Two same-uid `/v4/listen` sockets coalesce through a **racy user-global Redis
  pointer** — reproduced splitting one session into two conversations, with
  cross-device bleed risk. `client_conversation_id` is ignored (feature not
  deployed), and both app sockets send `source=desktop`, so the backend can't
  tell mic from system.
- Mic-only sessions keep `/v4/listen` (one socket — the pointer is safe, and the
  server-created conversation is correct today).

## The design

1. **During a screen session** both lanes stream via
   `wss://api.omi.me/v2/voice-message/transcribe-stream` (transcription-only,
   creates NO conversations) using listen mode `'transcribe'` — a distinct mode
   value so PTT's single-at-a-time supersede sweep never kills a screen lane
   (`src/main/ipc/omiListen.ts`). Zero conversations mid-session → the
   duplication race is structurally impossible.
2. **Raw segments are retained per lane** (`lib/sync/segmentRetention.ts`): the
   display path discards from-segments fields, so each lane keeps its raw
   `BackendSegment`s, stamped with **wall-clock session-relative offsets at
   arrival**. Stream timestamps track cumulative *audio* time (the VAD gate
   compresses silence out), so each batch is anchored to `Date.now() - start`
   and stream times only order segments *within* a burst. Re-emitted segment ids
   upsert in place, keeping their original wall-clock start.
3. **On stop** (`useRecorder.stop()`): both lanes get `finalize` (2.5s
   trailing-segment window), then `lib/sync/mergeLanes.ts` interleaves the lanes
   by wall-clock (system is never `is_user`; its speaker ids are offset past the
   mic lane's) and the row is saved locally with the merged segments and outbox
   state `pending` **before** any network call. Then
   `POST /v1/conversations/from-segments` with `source='desktop'` (the only
   provenance field that round-trips), `client_platform='windows'`, real
   `started_at`/`finished_at`, and `client_session_id` = the local conversation
   id (ignored by prod today; becomes idempotency when upstream deploys).

## Outbox semantics (`lib/sync/outbox.ts`)

The outbox sends a stable `client_session_id` on every attempt. Older cloud
rows may lack the key, so retries still check the list before posting.

```
local_only ─▶ pending ─▶ posting ─▶ done
                 ▲          │  ╲
                 │          ▼   ▼
                 └────── failed  unconfirmed ─▶ (dedupe) ─▶ done │ posting
```

- The row is persisted **before** the first POST.
- `failed` = an HTTP error *response* arrived (server created nothing) → safe to
  re-post. `unconfirmed` = timeout / network drop after send (ambiguous).
  Unclassified errors default to ambiguous.
- A retry from `unconfirmed` **must** first check `GET /v1/conversations` for a
  matching `external_data.from_segments_client_session_id`. An explicit different
  session or non-desktop source rules out adoption. Only unconfirmed uploads
  can match a legacy row by time. Both timestamps must be within two seconds
  and segment count breaks ties. A malformed list defers the retry.
- **The pending→posting flip is a DB compare-and-swap** (`db.claimConversationForPosting`
  — `UPDATE … SET sync_state='posting' WHERE id=? AND sync_state IN (pending,failed,unconfirmed)`,
  returning whether it won). Two drivers can target one row (stop()'s
  fire-and-forget sync + the Conversations retry pass running a row it read
  before the first sync moved it on); the in-process `inFlight` Set only guards
  *concurrent* drivers, so `syncLocalConversation` also **re-reads the row fresh
  from the DB** before deciding (bails if already `done`), and the CAS gates the
  single POST — the loser returns `{status:'skipped'}` and never posts. This is
  what makes duplicate-prevention independent of backend list freshness.
- Reading a `posting` row that no window is sending (`uploadGate.ts` knows which are) turns it
  into `unconfirmed`: the app or window closed mid-POST (`src/main/ipc/conversationOutbox.ts`).
- A retry pass sends one request per row, with none of the API client's own retries. The
  first answer that points at the server (no answer, 401, 408, 429, 502, 503, 504) ends the
  pass, and the next pass waits for its Retry-After. Rows with fewer attempts go first.
- Frequent auto-retries stop after `MAX_AUTO_SYNC_ATTEMPTS` (10). A row whose last error was
  such an outage, or whose answer was lost (`unconfirmed`, so the cloud list is checked before
  it is sent again), goes on once a day, also across restarts, up to `MAX_SLOW_SYNC_ATTEMPTS`
  (40) in all. A cloud check that fails counts as an attempt too, and sends nothing.
  After that the row stays visible as
  **Sync failed** with a **Retry** action (`resyncConversation`, resets the
  attempt counter via `claimConversationForPosting(id, resetAttempts=true)`).
- The server accepts at most 500 segments, so `compactSegments` merges neighbours
  (all text kept, mixed groups labelled `MIXED`) for the request only; the stored row
  keeps the originals. A row refused for its size before compaction existed gets one
  fresh set of attempts; errors from a compacted upload start with `compacted: `.
- Sign Out wipes this table. `requestSignOut` (`lib/signOut.ts`) first gives pending
  rows up to 10s to upload, then asks before deleting any recording with no cloud copy,
  including `local_only` rows. Before counting it closes the upload gate
  (`src/main/ipc/uploadGate.ts`), which every window passes before each send, and waits
  for requests already sent. The gate reopens when sign-out ends, fails or is declined.
  A response lost after the server accepted an upload still leaves the row `unconfirmed`,
  so it is counted as not uploaded. The kill switch is `windows_recording_recovery_kill`.
- State lives in `local_conversation` (columns `sync_state`, `segments_json`,
  `cloud_id`, `sync_attempts`, `sync_error`) added by **versioned migration 1**
  (`src/main/ipc/dbMigrations.ts` — `PRAGMA user_version`, ordered, exactly-once,
  per-migration transactions; tested against a fixture db with the old schema).

## UI (`pages/Conversations.tsx`)

- Local recording rows badge their outbox state: **Sync pending** (queued /
  in-flight / unconfirmed), **Sync failed**, or the legacy **Not synced**.
- The list reads cloud pages as the person scrolls (`lib/conversations/cloudPages.ts`), so
  "not in the loaded rows" never means "not on the server". Local rows older than the
  loaded pages wait for those pages, or show at once after a page failed.
- On each list load: awaiting-sync rows whose cloud twin appeared are adopted as
  `done` and hidden (the cloud row wins); a throttled retry pass (≥60s apart,
  ≤10 attempts/row, then daily) pushes stragglers.
- **Backfill**: when legacy `local_only` recordings exist, a quiet banner offers
  "Sync past recordings" (`lib/sync/backfill.ts`) — segments are synthesized
  from the saved display transcript, each row is queued (`pending`, segments
  persisted) before its POST so the run is resumable, paced at **≤25/hour**
  (sliding window in localStorage) under the 30/hour from-segments limit.

## Known prod quirks (relied upon / tolerated)

- from-segments conversations process asynchronously; **DELETE before
  `status=completed` can race and resurrect** — the app never deletes its own
  synced rows early, and the E2E harness deletes only after `completed`.
- The generated title stays the raw first-segment text (overview/category/action
  items are processed normally).
- `client_platform` is accepted but doesn't round-trip; rely on `source`.

## Testing

- Hermetic units: `npx vitest run src/renderer/src/lib/sync src/main/ipc/dbMigrations.test.ts`
  (retention/stamping, merge, outbox incl. the unconfirmed-dedupe path, reconcile,
  backfill planner/parser, migrations against an old-schema fixture db).
- Live-prod E2E: `pnpm test:e2e:conv-sync` — simulates a screen session at the
  lib level (two real transcribe-stream lanes → merge → POST → poll to
  completed → assert → DELETE → verify by re-list). Auth via
  `OMI_E2E_REFRESH_TOKEN` in `.env`, opt-in `OMI_E2E=1` (the runner sets it);
  never runs in plain `pnpm test`. All created content is labeled
  "Omi test fixture" and deleted, with an afterAll cleanup backstop.
