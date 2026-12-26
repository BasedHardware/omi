# Retain a signed phone original when a closed job only references processed chunks (#29267)

The [separate archive](../sync-and-recovery.md#signed-phone-original-retention)
keeps both copies. Chunk timing and decoded audio cannot establish the original
Opus bytes. The phone file is decoded and checked before reservation, then
stored under its conversation and verified by generation, length,
CRC32C and plaintext SHA-256. Retry reads an accepted generation without
recreating it. Only the final completed response counts as `s1_stored`.
This counts responses and makes no claim about transcript coverage or local cleanup.

The reservation and conversation marker precede storage. A failed write can
leave a charged reservation and defer merges until acceptance or cleanup. Merges for retained originals remain deferred. Only an empty slot may be created
without a previous generation. The payload requires that slot's exact live
generation, so deleting the slot also fences a late payload. Revocation
retires the unaccepted reservation before removing its object and releasing
capacity. A competing accepted receipt wins against cleanup. An interrupted
cleanup keeps a durable due time. The periodic staging maintenance pass
reads up to two due reservations per tick, independent of upload permission
or rollout flags. It retries retirement after 60 seconds and reclaims
abandoned unaccepted reservations after 30 minutes. The deadline never
licenses a late audio write. A delayed initial create whose response is
observed after erasure deletes only the empty generation. A lost response
or cleanup error can temporarily leave an empty object name. The first
reservation arms a per-bucket checkpoint. Each maintenance pass reads the
checkpoint and, when due, one page of up to 128 object metadata entries.
The scan follows the page token after a minute and restarts 30 minutes
after the last page. Only zero-byte slots older than 30 minutes with a
matching reservation marker and generation qualify for removal, subject
to legal holds. No audio bytes are read by the sweep. Status polling checks
authority on both sides of full generation, digest and decode verification. Existing account grace and legal holds
apply. Turning sync off stops new admissions and preserves earlier originals.
The signed S1 and separate archive keys must both identify the same owner
with enforcement on. Only a single file from a closed Python rollover is
eligible. The terminal receipt uses the existing bp_wh_ status with reason
`original_stored`. Archive objects under `record-wal/` have no automatic expiry.
Account and conversation erasure cover all generations in both buckets.
Deploy erasure readers first. Keep the separate owner key empty until QA.
Roll back by clearing that key and retaining the readers.

[Multipart tests](../../../tests/unit/test_record_wal_original.py) cover
both routes, corruption, permission changes and lost replies. [Firestore
emulator tests](../../../tests/unit/test_record_wal_handoff_emulator.py)
exercise contention and deletion during late writes. Release requires two
playable device successes with local cleanup after acceptance, plus a forced
failure with the local file intact. Unsigned uploads stay out of scope.

The [old unsigned original trial](2026-12-22-old-phone-original.md) adds a separate, default-off selector and requires one full file.

## Playing a separate original

Deploy the playback and erasure readers before enabling the single-owner
writer. At most 128 original files (including reservations) can occupy a
conversation. Further uploads stay on the phone. Acceptance publishes the
handle on the target in the receipt transaction. Audio removal clears the
index. A missing or inconsistent index prevents completion.

The signed-in web conversation panel lists these handles from
`GET /v1/sync/audio/{conversation_id}/urls` under `original_file_ids`.
Opening a file requests WAV through the authenticated download endpoint.
The server verifies the receipt and both conversations again after decoding.
The response is private and uncached. The player releases its local URL on
switch or unmount. The file stays separate from live playback, transcript
timings and billing. Previously shipped mobile clients ignore the extra
field. Clearing the writer key retains access to verified copies.

A hidden V3 recording must have exactly one distinct claimant, a completed
visible card with a matching recording ID and piece. The same transaction
publishes its handle on that card. The hidden source cannot serve playback.
Missing, split or inconsistent links refuse admission. Removal of the link
or its card invalidates later polling and downloads. Quarantine or partial
deletion on either recording blocks the entire original because a deleted
time interval cannot safely be mapped to the original packet bytes.

## Keep rollover originals within the recording that owns their erasure

The [separate original](../sync-and-recovery.md#signed-phone-original-retention)
is stored and erased under the later recording. The manifest freshness check
allows a file timestamp up to 30 minutes outside that recording. Before
reserving storage or acknowledging custody, require both recording windows
in order, the full file duration from its Opus samples inside the later
window, and a start more than 60 seconds after the first recording ends.
This leaves room for trailing audio after the last recognized word.

[Both upload routes and status polling](../../../tests/unit/test_record_wal_original.py)
reject ambiguous intervals, including changes during upload or readback.
The phone keeps its copy. Existing playback privacy checks, packet replay,
erasure scope and the default-off writer key are unchanged.
