# Late audio older than its finished units

`2026-12-25-late-rollover-upload.md` compares a late file with finished units. Those expire 45 days after they finish,
so older files were always refused (`no_units`). With `late_rollover_old_files` on as well, `_compare_words` in
`utils/batch_pipeline/late_rollover.py` decides about files whose sound is over 45 days old:

1. Time with words is there. It counts the words of the recording, its later parts, any other recording of the same
   iPhone, and the conversation our system merged one of them into. A line counts with 2 s on either side, so nothing
   closer to it is sent.
2. Covered time may still hide a hole that the file would fill, so speech in it needs words too:
   - Up to 10 s between two lines count as a pause. Speech there is doubtful.
   - A finished unit proves only that silence was heard, because its time includes the silence that the decoder puts
     between two files up to 30 s apart. The same goes for what Go has listened to. Speech there without words is
     doubtful.
   - Lines are joined over pauses of any length (`TranscriptSegment.combine_segments`). The speech in a line's time that
     its words do not fill at three words a second is hidden speech. 10 s or more of it in one line refuse the file
     (`long_line`). Less is doubtful when it is over a third of the speech there, which is under two words a second.
   - Doubtful speech follows the rule for missing seconds that are stored without being transcribed: up to 10 s an
     upload, and no more than what is there. More refuses the upload (`no_words`). Speech in holes under 2 s is added to
     it (`unit_holes`).
   - Beside a line the limit is wider, see below.
   - Short lines and pauses are not looked at alone. So over the whole upload, the words must also fill at least two
     thirds of the speech in lines and short pauses, else the file is refused (`long_line`), unless 10 s or less are
     unfilled. The unfilled seconds of accepted files are counted as `unfilled`.
   - What words cannot show: two words a second pass, so of somebody who speaks four, half can be missing. The original
     is stored either way.
3. Time without words is missing. Without speech the originals are stored and the upload is completed. Speech goes
   through the ordinary admission as a quiet conversation of its own, also where live sound is stored under
   `raw-live/`. The main rule refuses that (`live_sound`), because a unit may still turn that sound into words. Here
   every unit that still exists for that time is read, and one that is not finished refuses the upload (`unfinished`).
4. Another phone, computer or an Android id proves nothing. Where it has words, missing speech is refused
   (`other_conversation`). Where it has none, it does not matter.

## Speech beside a line

The first or last word of a line may lie up to 2 s outside its time. Speech there is never sent, because it could double
that word. If it fills no more than half of the time there, it is taken for the line's own. Otherwise it may be speech
that gets no words, though the phone may delete its copy after the answer. This is accepted within these limits:

- at most 2 s on each side of a line,
- at most 10 s in an upload, together with the doubtful speech and the short holes above,
- never more than what is there and what is sent, together,
- only in a file from which speech is sent. A file from which nothing is sent keeps the strict rule: no more than what is
  there.

As in the main rule, each file counts for itself, and what is there of one says nothing about the next. Example: a file
of 18 s ends where the first line begins. 16 s are sent, and 2 s stay without words. Without this rule all 18 s would
stay on the phone. The original is stored either way. These seconds are counted as `edge`.

| Situation | Answer |
| --- | --- |
| Merged away by our system | Compared with the conversation that is left. |
| That one deleted by the person, or gone | Refused (`deleted`). |
| `deleted` without a merge target, or a deletion marker within 12 h before the file | Refused (`deleted`). |
| Marker without a time | The deleted row still tells it, else refused (`deleted`). |
| Up to 1,023 deletions after the file | Read. More are refused (`many_deletions`). |
| Sound from before 9 October 2026 15:03 UTC | Refused (`before_markers`): markers did not keep a time yet. |
| Discarded, or merged into, by our system | Compared. The old row never changes. |
| Discarded or merged by the person, locked, or its audio removed | Refused (`restricted`). |
| A v3 card of that time that the person discarded or merged by hand | Refused (`restricted`), as for younger audio. A card whose text the person corrected does not refuse. |
| Files over 12 h before the start or after the end of the conversation they name | Refused (`not_this_recording`), as for younger audio. The phone's clock was wrong then, and deletions have the right time. |
| A unit with any `recovery_state` | Refused (`unfinished`): its words may be held back. |
| Text edited by the person | Refused (`edited`). |
| Text without a time | Refused (`unplaced`). |
| Recording never closed | Compared if it ended within 12 h of the file, else refused (`unfinished`). |

Everything else is as in the main rule: cutting at every hole between files, reading back the stored originals, also
when the same upload comes again, the second comparison before any accepting answer, erasing new copies after a
deletion, also what an earlier try left behind (here also when a try is refused as `many_deletions`), the limits per
account, process and minute, the allowance, and the refusals for speech inside or next to a recording and for accounts
without v3 cards. The age limit of an upload (`SYNC_BACKFILL_MAX_AGE_SECONDS`) is not touched.

Two things also change for younger audio. The same upload sent again is checked against up to 1,023 deletions instead of
63. And while an account is under a legal hold, a refused upload leaves its new copy.

The originals are linked to every conversation of this phone at that time and to the one another was merged into. If
speech is sent, they are also linked to every session Go may join it to. Deleting any of these erases the files.

Accepted files count as `old_covered`, `old_silent`, `old_leftover` and `old_sent` in
`omi_record_wal_handoff_late_rollover_uploads_total`. `long_line` and `no_words` in
`omi_record_wal_handoff_late_rollover_seconds_total` are the speech that kept such files on the phone. `edge` is the
speech beside a line that was accepted without words, and `unfilled` the part of `covered` that is more than its words
take.

Rollback: deactivate `late_rollover_old_files`. Files are refused again, and conversations already made stay.
