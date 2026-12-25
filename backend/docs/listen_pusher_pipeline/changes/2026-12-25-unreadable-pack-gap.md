# A recording with an unreadable pack is transcribed without that pack

Since #29377 one live pack that cannot be placed refuses the whole recording, and after a day the recording goes to
`dead` with nothing to bring it back. Of the 3,956 recordings that went there on 2026-12-20, 3,938 had this reason.
In the packs that were checked the audio was intact, but the frame positions in the manifest overlapped.

The refusal protected one thing: a recording must not pass as complete with a silent hole in it. That stays. What
changes is that the rest of the audio no longer pays for the hole.

**Which packs.** Only those whose bytes and manifest are what the writer stored, but whose frames have no place:
`frame_overlap`, `frame_gap_marker`, `frame_field`, `frame_table_shape`, or no single manifest (`missing_manifest`,
`ambiguous_manifest`). A wrong checksum, a manifest of other media, another gap count or an unknown format still refuse
the whole recording. The part of a pack that encoded audio covers is not a gap.

**When.** Some audio is readable, the recording passes every check of a full admission, and for two hours nothing has
changed: neither the stored audio nor the unreadable packs, counted from the end of the recording at the earliest. The
job keeps the clock in `record_raw_gap`. An unreadable pack at the very end counts as a named gap, a missing end still
waits. Then one transaction reads the row again and turns the job into a partial coordinator. It refuses a recording
that is deleted, being deleted or changed, BYOK, or that was ever admitted before.

**After that** it is an ordinary [partial recording](../../../utils/batch_pipeline/CONTRACT.md). It is never marked
complete. `partial_run.raw_gaps` holds the start, end and code of up to 256 gaps and `raw_gap_count` all of them. The
hourly look at the stored audio also accepts gaps, so a middle that becomes readable is added once, to the same
conversation. Nothing is deleted, and the phone gets no receipt for a gap.

**A wake no longer repeats a page in work.** Both ways to wake a partial recording (`wake_partial` and
`prepare_recovery`, and its twin in `backend-go`) used to drop the unfinished page and plan all of its audio again,
also what was already recognized. Now the wake sets `rescan_pending`. A page in work is finished first. A page that
was never admitted is planned again at once. A page that has only recognized and stuck units (`quarantine_parked`,
`dead`) is closed: the recognized units count as covered, and the next plan holds the rest and the new audio. The
units are looked at once an hour.

**Dead letters** keep the exact refusal in `record_refusal_code`. Recordings that are dead today do not come back by
themselves. They are returned in bounded batches, by a list, through the private `POST /v2/batch-pipeline/requeue-record`.
Nothing of them was ever admitted, so nothing is billed twice. A returned recording waits its two hours like any other.

Switches: `RECORD_AUDIO_PARTIAL_ENABLED=false` brings the whole refusal back. There is no new switch.

`omi_batch_record_raw_gap_attempts_total{outcome}` counts attempts: `refused`, `waiting`, `admitted`.
`omi_batch_record_raw_gap_seconds_total{code}` counts the seconds left out of admitted recordings.
