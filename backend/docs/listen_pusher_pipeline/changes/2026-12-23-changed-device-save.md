# Keep a copy of uploads refused for a changed device id (SCA-9435)

David approved saving and later recovering these recordings on 2026-12-23. This is the save step. The
[count](2026-12-23-changed-device-shadow.md) measures them; this keeps them past the phone's 60-day upload limit.

**The phone is still refused.** The answer stays 409 `record_capture_conflict`, never 202, so released apps keep
their file. When every file in the upload has a verified copy, the 409 also carries `X-Omi-Original-Saved: 1` and
`saved_sha256`, in upload order. Released apps ignore both. No transcript, minutes, summary or playback list changes.

## What is saved

An upload over 1 hour old whose device id is the only mismatch, when all of these hold in one snapshot:

- same account, source and platform, and the conversation's `recording_origin_id` is the id the phone sent, bound
  to this account;
- cloud sync is on, the recording is closed, Python owns it, and `lifecycle_blocked` is false;
- every file starts and ends inside the recording's own times, because audio beyond them may belong to a neighbor or
  to a deleted recording. If the id began in an earlier recording, the audio must also clear that one, because
  erasing it would not reach this copy;
- every file is complete 16 kHz Opus, and the count did not find the whole upload on the server already.

The writes re-read all of this. Finished transcription and an unexpired receipt are not required.

## Storage

Each file is a [separate original](2026-12-22-signed-phone-original.md): same reservation, empty-slot fence,
read-back, capacity limits, cleanup and erasure. Three things differ:

- Handles go to `record_wal_device_original_ids_v1`, which no playback route lists.
- The receipt keeps the recording's own device id. The phone's new id is in `device_changed_upload` and is not
  compared, so another id change finds the same copy.
- A file already in that list is not stored or read again.

## What the mark changes

`record_wal_device_original_v1` counts the copies. Only erasure and merges read it, so **finishing, retries and
repairs run as before**. #29729's `record_wal_original_v1` does stop some of them, which is why this has its own
field.

Until the recovery step or deletion clears it, the conversation **cannot be merged into another one**, because
erasing the other would not reach the copy. New audio beside it is never refused. The rules are in
[the merge guards](2026-12-23-archived-audio-merge-guard.md), which have served in Go and every Python service since
2026-12-24. Before rolling them back, set the percent to 0.

A copy is never saved under a v3 card, only under the recording itself, because later passes retire cards.

## Rollout

`RECORD_WAL_DEVICE_SAVE_PERCENT` is the only switch. Code defaults to 100; every production sync host is bound to 5
for the first deploy, then 50 and 100 by 2026-12-31, when the first known recordings reach 60 days. Before each step,
check errors, failed read-backs, any changed answer beyond the two added fields, and Firestore reads. Set 0 to stop
new copies.
`omi_record_wal_handoff_device_save_total{result}`: `saved` and `already` mean every file has a verified copy. `held` was
already in the recording, `repeat` was checked within 6 hours, and `skip_*` names the check that stopped it.
`failed`, `timed_out`, `incomplete`, `busy`, `capacity` and `conversation_full` leave the audio on the phone.
The first four try again. At most 4 uploads per process save at once, for about 20 seconds each.

## Not covered

Recordings held by Go never reach this path. A conversation holds at most 128 saved files.

Tests: `tests/unit/test_record_wal_device_save.py` and `tests/unit/test_record_wal_handoff_emulator.py`.
