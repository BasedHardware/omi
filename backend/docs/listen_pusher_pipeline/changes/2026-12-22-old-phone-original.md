# Preserve one old phone original on the existing conversation

Refs #29267. After the signing window closes, a phone may retry a full recording
without a manifest. Processed chunks alone cannot establish which original Opus
packets were committed. Keep the live audio and transcript intact and store the
uploaded bytes as a separate playable copy.

## Scope

Default off. There is no deployment binding. On backend-sync, the signed S1,
original retention and `RECORD_WAL_RETAIN_UNSIGNED_ORIGINAL_OWNER_KEY` selectors
must name the same owner. The unsigned replay selector must be empty. Clearing
the new key stops new writes while leaving playback, polling and erasure available.

Only the full sync route can qualify. Require an authenticated mobile upload,
one strict S1 file, no manifest or retry marker, an explicit Python owner epoch,
both session bindings and an already completed recording containing only
processed chunks. The file must fit the recording time bounds. The capture,
recording end and seal must all be older than six hours. Client coordinates
describe the upload and never prove a duplicate. Reject raw references,
sparse receipts and conflicting evidence. Existing privacy, deletion, visibility,
capacity and recovery checks apply.

## Confirmation and rollback

Reuse the [original receipt](2026-12-22-signed-phone-original.md) and its file
identity so retries cannot create another entry for the same bytes. Recheck
the QA selection at reservation and publication. Require generation-pinned
readback, size, checksum, plaintext hash and decoding before confirmation.
There is no additional processing job, usage charge or conversation. Retain
the separate record-wal object under the existing protection level until
erasure. Conversation and account deletion cover the copy, subject to existing
grace periods, holds and cleanup retries.

Count completed responses as `unsigned_stored` on sync. Retries can increment
the counter again. For QA require two verified playback runs with subsequent
local cleanup, then a failed readback with the local file intact. Stop on any
extra charge, missing card, playback error or premature local cleanup.
