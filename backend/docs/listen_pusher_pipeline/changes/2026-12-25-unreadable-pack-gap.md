# A recording with an unreadable pack is transcribed without that pack

Since #29377 one live pack that cannot be placed refuses the whole recording, and after a day the recording goes to
`dead` with nothing to bring it back. Almost all recordings that went there on 2026-12-20 had this reason.
In the packs that were checked the audio was intact, but the frame positions in the manifest overlapped.

The refusal protected one thing: a recording must not pass as complete with a silent hole in it. That stays. What
changes is that the rest of the audio no longer pays for the hole.

**Which packs.** Only those whose bytes and manifest are what the writer stored, but whose frames have no place:
`frame_overlap`, `frame_gap_marker`, `frame_field`, `frame_table_shape`, or no single manifest (`missing_manifest`,
`ambiguous_manifest`). A wrong checksum, a manifest of other media, another gap count or an unknown format still refuse
the whole recording. A pack without one manifest cannot be checked against it: its times are the ones stored with the
object. The part of a pack that encoded audio covers is not a gap. Another readable raw pack over the same time is not compared, so that
time is still named a gap.

**When.** Some audio is readable, the recording passes every check of a full admission, and for two hours nothing has
changed: neither the stored audio nor the unreadable packs, counted from the end of the recording at the earliest. The
job keeps the clock in `record_raw_gap`. An unreadable pack at the very end counts as a named gap, a missing end still
waits. Then one transaction reads the row again and turns the job into a partial coordinator. It refuses a recording
that is deleted, being deleted or changed, BYOK, or that was ever admitted before. The intake of each page reads the
deletion marks again after its audio was staged.

**After that** it is an ordinary [partial recording](../../../utils/batch_pipeline/CONTRACT.md). It is never marked
complete. `partial_run.raw_gaps` holds the start, end and code of up to 256 gaps and `raw_gap_count` all of them. The
hourly look at the stored audio also accepts gaps, so a middle that becomes readable is added once, to the same
conversation. Nothing is deleted, and the phone gets no receipt for a gap.

**A wake no longer repeats a page in work.** Both ways to wake a partial recording (`wake_partial` and
`prepare_recovery`, and its twin in `backend-go`) used to drop the unfinished page and plan all of its audio again,
also what was already recognized. Now the wake sets `rescan_pending`. A page in work is finished first. A page that
was never admitted is planned again at once, unless another worker admits it in that moment. A page is closed when none
of its units is in work: each is recognized, deleted by the owner, stopped by another privacy fence, parked, dead,
superseded, or failed at the provider with no retry left. The recognized and the deleted ones count as covered, and the
next plan holds the rest and the new audio. So audio that was passed over while cloud sync was off is planned again
after it is on. The units are looked at once an hour. A sweep can still bring a parked or dead unit back after that. Its audio is then recognized and
paid twice, as every wake did before for the whole page.

**Dead letters** keep the exact refusal in `record_refusal_code`: the fault of the pack in our own words (of an unexpected error only its type), or why the
transaction refused (`recording_gone`, `privacy_refused`, `byok_refused`, `already_admitted`, `state_changed`). Recordings that are dead today do not come back by
themselves. They are returned in bounded batches, by a list, through the private `POST /v2/batch-pipeline/requeue-record`.
Nothing of them was ever admitted, so nothing is billed twice. A returned recording waits its two hours like any other.

Switches: `RECORD_AUDIO_PARTIAL_ENABLED=false` brings the whole refusal back. There is no new switch. Off, partial
recordings whose 14-day limit (`record_dead_letter_deadline_at`) has passed, which is most of them, are refused at the
next pass. The limit is set while a recording still waits to become partial, and becoming partial does not clear it.
The others wait until their limit. A recording that still waits its two hours is refused once it is over a day old.
Switching on again does not bring refused ones back; `requeue-record` by a list saved before does. The same happens
after a rollback to the code before this change. Their audio stays.

`omi_batch_record_raw_gap_attempts_total{outcome}` counts attempts: `refused`, `waiting`, `admitted`.
`omi_batch_record_raw_gap_seconds_total{code}` counts the seconds left out of admitted recordings.
