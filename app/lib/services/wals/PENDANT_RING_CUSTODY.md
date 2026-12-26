# Pendant ring custody contract v1 (shared by the firmware PR and the app PR)

**Invariant:** the pendant frees audio from its SD ring only after the app has durably stored it, and
the app says so explicitly. Delivery over Bluetooth is not custody.

This contract is the single source of truth for both PRs. The app PR adds it to the repo at
`app/lib/services/wals/PENDANT_RING_CUSTODY.md`, and the firmware PR links to that path. If either lane
finds the contract wrong or unimplementable, it must stop and report rather than diverge silently. The
supervisor reconciles both PRs.

Ground truth today: `omi/firmware/omi/src/lib/core/storage.c` (commands 0x10–0x13; notifies
0x01–0x05); `sd_card.c` (`advance_read_seq_internal`: a seq below read_seq or above write_seq returns
`-ERANGE`, which surfaces as ack `SEQ_OUT_OF_RANGE` = 10); `app/lib/services/wals/ring_storage_sync.dart`.

## 1. Capability negotiation (backward compatible)

- The `NOTIFY_INFO` (0x02) payload is 31 bytes today: read_seq u64, write_seq u64, capacity u32,
  dropped u64, record_bytes u16, all big-endian.
- v1 firmware appends **byte 31: capability flags (u8)** and **byte 32: contract version (u8, = 1)**,
  (section 1c then appends ring_id, making the payload 41 bytes). Old apps read only the first 31 bytes and are unaffected. New apps treat
  a payload shorter than 41 bytes as `caps = 0` (legacy firmware).
- Flags:
  - `CAP_APP_ACK_RECLAIM = 0x01`: the firmware never advances read_seq on its own. No checkpoint advance
    on BLE send-completion, disconnect or DONE. Only `CMD_RING_ADVANCE` (0x12) or `CMD_RING_CLEAR` (0x13)
    frees ring space. ADVANCE is accepted while a READ transfer is active.
  - `CAP_LIVE_PERSIST = 0x02`: the firmware writes every captured frame to the ring, including while
    live-streaming, and emits live marks (section 3).
  - `CAP_ADVANCE_IDEMPOTENT = 0x04`: ADVANCE with seq ≤ the current read_seq is acked 0 (success, no-op)
    instead of `SEQ_OUT_OF_RANGE`.
  - `CAP_RING_ID = 0x08`: see section 1c.
  - Bits 4–7 are reserved and must be ignored.


## 1b. Opt-in for live persistence (required for old apps)

Old apps never ADVANCE live-persisted data, so new firmware must not persist live audio for them, or
the ring fills and overwrite-oldest discards audio.

- New command **`CMD_CUSTODY_ENABLE = 0x14`**, payload `[0x14, contract_version u8 = 1, requested_caps
  u8]`. The firmware acks with `NOTIFY_ACK` status 0, plus the granted caps where the ack format
  allows; otherwise the app re-reads INFO.
- The app sends it after each connection, once it has read INFO and seen `CAP_LIVE_PERSIST` advertised.
  Without an answer, or with one other than success or `INVALID_COMMAND`, it asks up to three times
  before it subscribes to live audio; until then the firmware writes the ring as if disconnected. If
  no try succeeds, live audio starts without a pendant copy, and the next start asks again.
  The firmware enables live persistence **for that connection only**. It reverts to legacy live
  behaviour (no ring write while subscribed) when a new connection has not opted in. While
  disconnected, the firmware writes the ring as it always has.
- `CAP_APP_ACK_RECLAIM` is **not** opt-in: it applies to all apps. Old apps already send ADVANCE after
  DONE (`ring_storage_sync.dart` ~619), so reclaim still happens.
  - Known cost: an old app whose sync is interrupted re-downloads from read_seq on its next sync, which
    can duplicate audio. That's preferred to loss.
  - The firmware PR documents this.
- An unknown opcode on old firmware returns `INVALID_COMMAND` (6). The app treats that as "no custody
  support" and continues in legacy mode.


## 1c. Ring incarnation (amendment, 2026-10-03)

Sequence numbers restart at 0 after CLEAR or metadata reinitialisation (`sd_card.c` `clear_ring_internal`
~550-570, load fallback ~361-367). A persisted `(seq)` alone can therefore free records from a
different ring generation that the phone never received. The fix:

- **`ring_id`:** a random 64-bit identifier stored in ring metadata, generated with the hardware RNG
  (never 0).
  - A new one is generated on every event that resets or invalidates sequence numbers: CLEAR, metadata
    loss or reinitialisation, recovery that cannot prove continuity, card swap/format, factory reset.
  - It never changes otherwise: not on reboot, advance, write or overwrite-oldest.
  - The firmware must never reuse a seq within one `ring_id`.
- **INFO:** v1 firmware appends `ring_id` u64 BE at bytes 33..40, so the payload is **41 bytes**. The
  layout is bytes 0–30 legacy, 31 caps, 32 contract version (=1), 33–40 ring_id. Enlarge the control
  notify buffer, and check the negotiated MTU fits; it already carries 31 bytes.
- **New incarnation-scoped command `CMD_RING_ADVANCE_ID = 0x15`,** payload
  `[0x15, ring_id u64 BE, seq u64 BE]` (17 bytes).
  - If ring_id ≠ current: ack status **`RING_ID_MISMATCH = 11`**, no change.
  - Otherwise: the same semantics as ADVANCE, plus `CAP_ADVANCE_IDEMPOTENT`.
  - Under these caps the app uses **only** 0x15 for advancing. Legacy `0x12` stays for old apps.
  - Advertise it with a new cap bit **`CAP_RING_ID = 0x08`**. All four bits (0x0F) ship together in v1.
- **Live marks carry the ring:** `NOTIFY_LIVE_MARK` (0x06) payload becomes
  `[0x06, ring_id u64, ring_seq u64, live_index u16]`, 19 bytes.
- **App rules:**
  - Persist `(device_id, ring_id, durable_seq)` and live-mark mappings keyed by ring_id.
  - On reconnect, replay or de-duplicate **only if INFO's ring_id equals the persisted one**. Otherwise
    discard the stale checkpoint; never advance on it.
  - Without `CAP_RING_ID`, never replay a persisted ADVANCE across connections. Advance only within the
    connection, after the READ that delivered those records.

## 2. READ / ADVANCE semantics under CAP_APP_ACK_RECLAIM

- The app sends `ADVANCE(seq)` only after every record below `seq` is **durably on phone disk**: written
  and flushed with fsync (`flush: true` or equivalent), with the WAL index entry for that audio persisted.
- The app may advance incrementally during a transfer, after each durably flushed chunk. That bounds the
  sync speed by the phone's flush cadence, not by RAM.
- On reconnect, before a new READ, the app re-sends `ADVANCE(last_durable_seq)` from persisted state, in
  case the previous ADVANCE was lost.
- **Legacy firmware (caps = 0):** the app runs the same code. The firmware already self-freed, so
  ADVANCE may return `SEQ_OUT_OF_RANGE`. The app treats ack 10 on ADVANCE as benign when its seq ≤ the
  firmware's reported read_seq. On legacy firmware the RAM window cannot be closed by the app. The app
  minimizes it with smaller chunks and an fsync before ADVANCE, and records the residual risk in
  telemetry.

## 3. Live persistence under CAP_LIVE_PERSIST

- Live audio packets on the audio characteristic are unchanged (same format, same latency). The ring
  write runs alongside them and never delays the live send.
- The firmware emits **`NOTIFY_LIVE_MARK = 0x06`** on the storage characteristic whenever a ring record
  is committed while a live subscriber is connected (about every 3–4 s at the nominal bitrate). Payload is 19 bytes per section 1c:
  `[0x06, ring_id u64, ring_seq u64, live_index u16]`. Fields:
  - `0x06`;
  - `ring_seq` u64 BE: records < ring_seq are committed to the ring;
  - `live_index` u16 BE: the live audio packet index (the same 16-bit counter carried in the live packet
    header) of the **first frame NOT contained** in records < ring_seq.
- Ordering guarantee: a mark is notified only after every live packet whose frames are in records <
  ring_seq has been queued on the audio characteristic before it, on the same connection. So when the
  app receives the mark, it has already received those live packets, unless the link dropped. Handle
  16-bit wrap relative to the previous mark.
- The app advances to a mark's `ring_seq` only after its live WAL frames up to `live_index` are durably
  flushed. Marks on a connection that dropped before the app's flush are simply not acted on, and those
  records stay in the ring.
- After reconnect, the ring range [read_seq, write_seq) can overlap audio the app already holds from
  live. Duplicate granularity is at most the records after the last advanced mark. The app should drop
  ring-read audio it can prove it already holds durably (by mark mapping). Where it cannot prove it, it
  keeps both copies; losing nothing takes precedence over avoiding duplicates.
- **Ring full:** v1 keeps today's overwrite-oldest policy and keeps counting `dropped` in INFO. Whether
  a full ring should instead stop recording is a product decision for David; neither PR changes it.
  The app surfaces "pendant storage nearly full" from INFO before it fills.

## 4. Out of scope for v1

Server-side "stored" receipts and repair; phone-mic capture; Limitless firmware. The app may still fix
Limitless's app-side ACK ordering (ACK only after fsync). No live packet format change.

## 5. Clarifications from the firmware implementation (draft #20450)

- **Opt-in ACK:** `CMD_CUSTODY_ENABLE` succeeds with `[0x01, 0x00, requested_caps & 0x0F]`. Only bit
  0x02 is a per-connection grant. Connect, disconnect and transport shutdown revoke it. INFO reports
  supported capabilities, not the current grant.
- **`live_index` counts BLE fragments, not Opus frames.** The live audio header is
  `[packet_index u16 LE][fragment_index u8][bytes]`; `packet_index` increments per fragment, and
  `fragment_index` restarts at each frame. A mark's `live_index` is the exclusive next fragment counter
  after the last fragment of the last complete frame in the committed prefix, modulo 65536. The app
  fails closed: no advance on a counter gap, an ambiguous wrap, or a fragmented frame.
- **Marks are suppressed, not continuous.** The firmware emits marks only for a contiguous,
  successfully queued live prefix on the current grant. Offline, unsubscribed, failed-live or dropped
  records break the run, and marks stay suppressed until READ plus a durable ADVANCE covers the earlier
  non-live records. A missing mark means retain and re-download. Do not assume a fixed mark cadence.
- **Uptime-flagged timestamps:** bit 31 (`0x80000000`) of a record timestamp means the low 31 bits are
  seconds since boot (RTC unset), not epoch UTC. The app reads such records as "no usable time".

## 6. Behaviour within v1 after the 3.0.24 field report (2026-11-15)

Nothing here changes the wire format or a capability bit. It records how both sides now behave inside
the v1 contract, and why. The report: one pendant on 3.0.24 drained its battery about 2.5 times faster
than on 3.0.21, and its ring backlog never cleared.

**Firmware.**

- **A status poll never writes the card.** The storage worker refreshes the status characteristic
  four times a second while a phone is connected. That refresh used the same call as INFO, which
  commits the buffered batch first. With live persistence on there is always a buffered batch, so the
  pendant rewrote a whole 16 KiB batch plus a metadata sector about four times a second for the whole
  connection. The poll now reports the same position from RAM (`sd_ring_peek_info`). `CMD_RING_INFO`
  and the start of a READ still commit first, so what they report is readable.
- **Timed flush depends on who else holds the audio.** A partly filled batch that contains a record
  the phone was not sent (offline, unsubscribed, failed send) is written within one second of that
  record arriving, as before. A batch whose records were all sent live may wait up to four seconds for
  more audio; at speech rate it fills and is written once in that time. That longer wait needs a link:
  "sent" is not "received" on a link that is dropping, so a disconnect writes what is buffered and,
  while there is no link, every record is back on the one-second bound.
- **Mark cadence** follows commits, so marks now arrive about every four seconds of speech, as section
  3 always said, rather than several times a second. The app must not assume a cadence (section 5).
- **The storage worker sleeps** until a command, a stop or a live mark wakes it. It used to poll every
  millisecond while connected.

**App.**

- **Bounded reads.** With `CAP_APP_ACK_RECLAIM` and `CAP_RING_ID`, a sync pass reads the ring in
  ranges of `ringReadWindowRecords` using the 13-byte READ, stores each range, sends
  `CMD_RING_ADVANCE_ID` past it, and only then requests the next. A pass covers what was unread when
  it began and does not chase records written during it. A dropped link costs at most the range in
  flight. Firmware without those capabilities keeps the single read to the write head.
- **A lost ADVANCE ack is settled by INFO.** The pendant commits an advance before acknowledging it.
  If no ack arrives the app asks for INFO and treats the advance as done when `read_seq` has reached
  it, instead of failing the pass and downloading the range again.
- **Proofs are dropped when the pendant releases them.** An acked advance moves the app's record of
  the pendant's read pointer and discards the ring and live ranges below it. A small in-memory list of
  just-released live ranges remains, so a read already in flight can still drop those records. Each
  proof check reads the WAL index once, not once per referenced file.
- **The live tail is not a backlog.** With live persistence the ring always holds audio the phone
  has received live and not yet released. The pendant emits a mark at the committed `write_seq` with
  every commit of an unbroken live run, suppresses marks until the read pointer reaches that run, and
  stops when an unsent record joins the ring (section 5). So a mark equal to the `write_seq` that INFO
  reports means nothing unsent is waiting, and one committed record beyond the last mark means
  something is. The comparison is exact: with any slack, a short unsent stretch followed by silence
  would never be read. The mark for a commit is notified just after the INFO that reported it, so the
  app waits `liveMarkSettle` before judging; judging early only costs a short read of audio that also
  arrived live.
  A range is proven between two marks, so nothing below the first mark of a connection can be proven
  live. The app therefore reads the ring only up to that first mark and leaves everything after it to
  the live proof. Once `read_seq` has passed the first mark and a mark covers the write head, it does
  not start a ring read at all. Otherwise it reads to the write head as before.
- **A recording that spans several reads is one recording.** The clock run and, when the pendant has
  no usable clock, the estimated start and the frame count since carry from one read to the next.
  They restart only where records were released without being read.

**Still true, and still costly.** After an offline backlog the pendant suppresses marks until the
backlog is read and advanced, so audio streamed live during that catch-up has no mark and is read from
the ring as well. At about 68 records per second read against 8 written, that adds roughly one eighth
to the backlog. Relaxing mark suppression would remove it and is a contract change, not made here.

## 7. Recoverable mobile batch mapping (app-only)

Automatic mobile batch may retain validated mark mappings across process death
under a unique original live-session identity. These speculative mappings never
constitute custody. Replay may pair them only with the same device/ring/session's
exact on-disk ordinal prefix after audio fsync and persisted WAL indexing, using
the ordinary mark-pair union and contiguous reclaim frontier. The index validator
must exclude unindexed replay discoveries. A different ring, missing file/index,
short prefix, counter gap, ambiguous mapping or foreign owner keeps the pendant
copy. The ordinary live path's process-local epochs are still not serialized.
This replaces re-download only where those exact proofs survive; it adds no
firmware command, server receipt or weaker sample-durability rule. See CUSTODY.md
for the default-on batch kill switch and recovery guard.

## 8. Download proof survives read/session lifetime (app-only)

For capability-scoped downloads, each file's WAL index transaction includes
`download_ring_id`, exact exclusive `download_seq_start` / `download_seq_end`,
`download_file_bytes`, and the existing device and account owner. Audio is
fsynced before this index commit. These coordinates reconstruct proof after a
crash between index commit and custody save; discovering an unindexed file does
not supply proof. A separate atomic, serialized per-device/ring receipt journal
also retains completed ranges after their live BLE epoch ends. Epoch changes
fence commands, not the identity of already-indexed downloaded samples.

Every release revalidates the persisted index, file length/frame count, owner,
ring and exact sequence interval. A fresh pass restores proof and replays its
contiguous prefix before refreshing INFO and choosing READ start. Missing,
truncated, foreign or unindexed refs invalidate their own ranges; no later range
bridges an unproven hole. A confirmed ADVANCE moves the in-memory validation
floor so later chunks do not reopen every older WAL. Download receipts remain
until fresh INFO confirms read_seq, preserving replay after lost/ambiguous ACKs.
Known validated spans inside a READ may be skipped to avoid another file; that
snapshot alone never authorizes ADVANCE, whose refs are validated again. A chunk
never joins audio on opposite sides of a skipped span. Malformed packed audio
is released only after §11 has kept its bytes; an exact-fit terminal frame is saved
in full.

One read owner covers the entire bounded-window pass through STOP, queued notification processing,
in-flight index saves and final exact-prefix ADVANCE. Cancellation completes the
read wait; a new pass cannot overlap its settling work. First-data (5 seconds)
and DATA-silence (15 seconds) deadlines remain. Completed indexed chunks renew an
ordinary coordinator pass; there is no total 30-minute ring-read limit. The OS
periodic capture-fenced window retains its existing hard limit. Legacy firmware
retains its original completion/ADVANCE rules.

Default-on rollback: `--dart-define=OMI_RING_DRAIN_RECOVERY_OFF=true` restores the
previous download-proof, decoder, ownership and timeout behavior. It does not
control the independent batch-proof switch. No v1 wire command or capability is
added. Historical phone files without exact ring mapping cannot be retrofitted
from timestamps, sample similarity or live ordinals alone.


### Receipt validation after R16 review

Every replayable audio reference now names its original non-legacy account,
physical pendant, ring incarnation, exact coordinates, byte length, frame count
and SHA-256 of the immutable fsynced file. The SHA-256 is the same file-byte
identity used by the upload capture manifest, not a second content scheme; WALs
had no previously persisted per-file digest to reuse. Digest and coordinates are
committed in the same WAL index transaction before a receipt can authorize
ADVANCE. Ordinary live, batch and downloaded WALs all use this contract.
Ownerless, legacy unscoped, hashless and corrupted index rows retain the pendant
copy. Existing files/indexes are never upgraded to authority by measuring them
at restore. Batch replay verifies the journal's fsynced prefix digest before
recovering its original ordinals, then commits the recovered full file digest.

An all-zero packed record has no samples but is still a ring record. A range
containing only empty records writes a canonical `.ring-empty` file naming the
owner/device/ring/exclusive sequence interval, fsyncs it, then persists a zero-
frame, zero-duration WAL index entry and digest. It is marked synced only to
exclude control metadata from audio upload; no server/audio acknowledgement is
asserted. Mixed chunks include their empty records in the same exact indexed
sequence interval as their audio. Empty reference lists never prove a range.
Missing marker/index, wrong account or a changed marker retains the records.

A separate 45-second persistence-progress watchdog stops BLE admission on a
stalled queue/fsync/index even after DONE. DATA does not renew it or the ordinary
coordinator; completed indexed chunks renew coordinator progress. Uncancellable
OS writes retain exclusive device ownership until settled. They cannot be made
proof or bypassed by a new reader merely because their watchdog expired.

The compile-time OFF switches remain; the validation hardening and rejection of
empty/unscoped/corrupted authority remain fail-closed in either build. The current
remote flags API serves an unbounded last-known-good server snapshot and supplies
no freshness grant, so it cannot implement absent/stale/unreadable => OFF by a
config key alone. A bounded server freshness contract is required before using it
for data release; see the Q12-AA R16 handoff. No remote configuration was changed.

Window validation reuses index rows only, with index-revision and account fences. Positive file checks are never retained between notifications: each duplicate suppression and ADVANCE hashes the overlapping current bytes again.

## Source positions for duplicate upload receipts

New capability-scoped downloads seal a frame count for each record alongside
the physical device, ring incarnation, exclusive sequence range and file
digest. A zero count preserves that sequence position. Empty-only markers
remain local. A live WAL can start inside a record and carries that frame
offset. Two validated live marks bind complete frames on the same grant.
The matching INFO must show that the opening sequence was still retained when
the closing sequence committed. For multi-record marks the observed lengths
must force each record boundary.
Uncertain intervals retain the existing upload path.

The next eligible live frame carries the retrospective mark to the immutable
server manifest. Losing that carrier leaves the server without a witness.
The upload header uses a hash of the physical device identifier. A whole-file
match against admitted live bytes can settle the upload through the server
duplicate receipt. Pendant ADVANCE continues to require verified phone-disk
custody. Rollback uses `mobile-wal-source-positions-off=true`.

## 9. Legacy CV1 3.0.20/3.0.21 windows, receipts and backoff (app-only)

Legacy firmware (31-byte INFO, contract 0, caps 0, no ring id) keeps the rules
in §6 and adds three app-side parts. None changes firmware, the WAL upload path
or the custody contract for capability firmware.

**Bounded windows** (`legacy_ring_windows.dart`). When the pass uses legacy
framing and drain recovery owns the reader, a pass reads 13-byte CMD_RING_READ
windows of 36, 72, 144, 288 and 576 records instead of one unbounded read. The
ladder is kept in memory per device (at most 8) across passes. It climbs one
rung after a window that requested the full rung and advanced, and drops to 36
after any incomplete window. Each window is flushed and stored at its end; no
tail is carried into the next window, because 3.0.21 frees a window at DONE
before the app has stored it. `_readRingRange` completion rules are unchanged:
DONE consistency, full proof, the 3.0.20 `clean` gate and one ADVANCE per
window. A 3.0.20 window that stays unclean logs `legacy_window_unclean` and is
never advanced. Other caps-0 firmware keeps the single read.

**Content receipts** (`legacy_ring_receipts.dart`). Without a ring id a stored
record is identified by content: the first 16 bytes of SHA-256 over the raw
444-byte record as drained. A receipt is one contiguous seq run in one WAL
file, kept in `<docs>/pendant_ring_custody/legacy_receipts_<device>.json`
(tmp + flush + rename, serialized), scoped to the signed-in owner, expiring
after 14 days and capped at 4096 records. It is written only after the WAL is
flushed and its index row is durable; legacy windowed chunks now stamp the
file digest for this. Every use revalidates the receipt as `_validateIndexedWal`
does: index row present, not corrupted, on disk, same owner as the receipt and
the current account, same device, frames and digest, no ring ids, file length
and SHA-256 unchanged, all inside an `indexRevision` fence; nothing is
memoized across notifications. A record is skipped only when device, owner,
seq and fingerprint all match. Skipped seqs fold into the proven sequence, so a
duplicate run in the middle of a window cannot stall its ADVANCE, and they are
revalidated before that ADVANCE. The same seq with different content purges
every receipt (ring cleared or reset); so does a write head below any receipt
at pass start. Runs below the read pointer, or below a successful ADVANCE, are
dropped. After a guard resync the read stops matching and recording.

**Off-charger shutdown backoff** (`legacy_ring_backoff.dart`). Legacy firmware
powers off on one low 5-second battery sample, so reading a sagging cell causes
the shutdown it then retries. A strike is a windowed legacy pass that loses the
link (stream closed or connection epoch changed; not an app cancel or the 15 s
idle expiry) within 15 s of its first READ while charging is not known true.
Three strikes defer automatic passes for 5, then 15, then 60 minutes; a pass is
admitted at expiry as a probe. A completed pass, a read that kept receiving
transfer data for 20 s after its first READ (measured to the last DATA, not to
when the pass ended), charging observed true, or a manual sync clears it. A
pass that ends later without a lost link and without 20 s of data (the pendant
went silent and the idle timer ended it, or the app cancelled) leaves the
strikes unchanged: it is neither evidence of a brownout nor of a healthy read.
A user's Sync tap counts as manual on both paths: the independent drain and,
with `mobile-pendant-independent-ring-drain` off, the coordinated pass that
`WalSyncs.prepareManualRetry` arms. Unknown charging defers.
State is per device in SharedPreferences (`legacyRingBrownoutBackoffV1`, 8
devices, 24 h expiry, entries more than 60 minutes ahead ignored as a clock
jump). The gate runs in `syncAll` before sync state changes and does no I/O
unless engaged.

**Capture mute on legacy firmware.** Capture mute first ships in 3.0.23 with a
41-byte INFO, so a 31-byte INFO on the current connection proves there is none.
`setCaptureMuted` skips the features read when this connection already proved
no capture mute, or when it has a 31-byte INFO and the pendant is known legacy.
That evidence is scoped to the physical connection: a lost link clears the INFO
and the evidence epoch, so 3.0.23+ firmware still fails closed on a failed read.

**Implicit state.** Window ladder: process memory, lost state restarts at 36.
Receipts: owner-scoped atomic file validated on every use; a missing or stale
receipt only causes a duplicate. `fileSha256` on legacy ring rows: new rows
only, and only those are referenced by receipts. Backoff: SharedPreferences
with expiry; lost state costs at most three strikes. `lastChargingStatus` and
the mute evidence epoch: reset on connect and loss. Kill switches (read once per
pass; absent or unloaded keeps the fix on): `mobile-ring-legacy-windows-off`
(also turns off receipts), `mobile-ring-legacy-dedup-off`,
`mobile-ring-legacy-backoff-off`.

Residual risks: a crash between the index commit and the receipt write stores
one chunk again; once a synced copy is purged its receipt fails validation and
the record would be stored again; on 3.0.21 a WAL deleted between a skip and
the pre-ADVANCE revalidation was already freed by the firmware at DONE.

## 10. Old records on an updated pendant (app-only, #27949)

3.0.23+ adopts the ring of 3.0.20/3.0.21, so the records in front were written
by the old firmware. Those end with the size of a frame stored in the next
record, followed by whatever the uncleared buffer held. The custody writer never
stores a size without its frame and fills with zeros. The decoder is therefore
chosen per record, not by the connected firmware (`LegacyFramedRecords`).

- Every record goes through the strict decoder first. Only a record it refuses
  is considered, and only under CAP_APP_ACK_RECLAIM with a ring id.
- It must have the old shape: an RTC timestamp, valid encoder frames from byte
  0, one size of 2..160 directly behind them, reserved last byte 0.
- It must be proven old. Proof is a pair of blocks from one uncleared buffer:
  the second opens with the size the first announced (or the first is filled
  exactly), and behind the second's final size stand the first's bytes, with at
  least one non-zero byte (eight behind an exactly filled block). Zeros prove
  nothing, the custody writer leaves them too. A copy of the block before proves
  nothing, a repeated notification delivers one.
- The pair is either the record before and this one, or two of the next 16
  records, found before any record only the new writer makes (room left behind
  its frames, or the uptime flag). The ring runs old to new once, so everything
  in front of a proven pair is old. Only damage is then left to rule out: behind
  the size stand zeros (a restart) or the bytes of the block before, or the next
  record opens with that size.
- A record the records behind it do not settle yet is neither saved nor
  released; the next READ asks for it together with them. When nothing follows,
  it is refused.
- Anything else is refused: the pass fails visibly, the diagnostics name the
  record, and it stays on the pendant until §11 has kept its bytes.

Only the last record read is remembered. A read that ended inconsistent may
have delivered shifted bytes under its sequence numbers, so a record from it can
still prove the next one old but never refuse it or call it new.

Accepted records are saved, indexed and released like any other. Each pass that
met such records logs `legacy_framed_records` with two counts (accepted,
refused), which are also in the diagnostics export.

Residual: the last old block stays refused, and is kept raw (§11), when nothing
proves it: the block before it is not known (it is the only one
left, the app restarted exactly there, or the pendant restarted just before it),
or that block was filled exactly and fewer than 8 non-zero bytes stand behind
the final size. A block alone between two restarts is read only when a proven
pair stands behind it.

**Pause.** The old firmware has no capture mute, so a record known to be old goes
through the pause filter of 3.0.20/3.0.21 whatever the pendant runs now: same
stored windows, same one-second margin after the tap, same fallback to the
stored position without a valid clock. A record goes by its one timestamp,
whole. That includes exactly filled blocks that a proven pair behind them
places in the old part, which the strict decoder accepts. All other records
never meet the filter: the pendant's own mute covers them. An exactly filled old
block with no proven pair behind it, in practice one of the last old blocks
(about 1 in 80 is filled exactly), is therefore not filtered. A dropped record
is stored as an empty marker (range only, no audio, nothing to upload), which is
what lets ADVANCE release it.

The windows (`legacyCapturePauseWindowsV1`, SharedPreferences) survive an app
restart and a firmware update. They are gone after sign-out, after a reinstall
or on another phone, 30 days after the pause ended, or past the newest 64
pauses; pauses made before the app kept windows were never stored. Without a
window that covers it a record is kept.

## 11. Records that do not decode (app-only, VP-03)

One record the decoder refused used to stop every read at its position. The
phone asked for it again forever, and good audio behind it was overwritten as
recording went on. Now the phone keeps the bytes and reads on:

- The first refusal still ends the read. Nothing is saved or released: the bytes
  may have come in wrong. The app remembers the record in memory.
- **Two real reads.** Only a second READ command to the pendant that returns the
  same bytes for the same pendant, ring id and sequence proves what the card holds.
  Different bytes replace the remembered ones and prove nothing.
- **Write, flush, read back, then release.** The phone writes the 444 bytes into the
  `.ring-empty` marker of that position (`raw`: sequence to base64), fsyncs it, reads
  the file back and compares every byte, and indexes it with its digest. The ordinary
  proof then hashes the file again before ADVANCE. If any step fails (storage full,
  I/O error, changed bytes, index not durable), nothing is released and the next read
  tries again.
- **A crash loses and repeats nothing.** Once indexed, the next connection releases the
  record from the index without reading it again. Before that, the pendant still has it,
  and saving it again replaces the same file, which is named by its content.
- **At most three per connection.** After that the record is refused, as with the kill
  switch, until the pendant reconnects. A decoder bug or a new format must not empty the
  pendant into files nothing can play.
- Only under CAP_APP_ACK_RECLAIM with a ring id. Older firmware is unchanged.

**Ownership and cleanup.** The marker belongs to the signed-in account, like any
recording. After sign-out it stays on the phone, hidden from other accounts; account
deletion removes it. That includes a file the app wrote but died before indexing, even one
cut short: it names its owner ahead of the bytes, and account deletion (or, if interrupted,
the next app start) looks for such files by owner. It is never uploaded and never gets the audio proof automatic
retention and "Free up space" require, so only "Delete everything" removes it earlier.
Nothing decodes the kept bytes yet.

**Telemetry.** `Undecodable Ring Record` with `outcome` (`kept` or `session_cap`), the
count on this connection and the firmware version. No bytes, position or device id.

**Implicit state.** The remembered record and the count: process memory, one per reader.
After a restart the record needs two more reads. Kill switch: `mobile-ring-raw-record-off`
(absent or unloaded keeps the fix on). With it on, nothing is saved raw, released or
skipped. Records kept before it is set stay kept.

A batch the card cannot return at all (VP-02) is not covered. There are no bytes to
keep, and READ answers a bad batch and a busy card with the same status, so the app
cannot tell a permanent loss from a passing one.
