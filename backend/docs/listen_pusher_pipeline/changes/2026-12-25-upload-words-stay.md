# 2026-12-25: a phone upload's words stay where the server has none

- A batch unit's transcript replaced every old line whose middle lies in the unit's span. Where the server had no sound,
  or wrote almost nothing, the phone's line was deleted and nothing took its place.
- When a phone upload joined the recording (`sync_recorded_end_at` is set; a late live line sets it too),
  `replace_record` now removes an old line only if the server wrote about the same words (`upload_words.replaced`). A
  line stays whole if any of these is true (two characters of a script without spaces count as a word):
  - the server lacks at least 5 of its words in a row, or more than half of them, or more than a third if the line has
    fewer than 8 words;
  - the server skipped words: it wrote nothing in place of 3 in a row, or of more than a quarter of the line. Words
    the server gave to another speaker do not count as written in place, nor do words another line of the phone brought;
  - the server had no sound for the whole line, on the phone's clock or on the corrected one;
  - the server had no sound for at least 0.3 s of it, and lacks a word within 3 s of that pause, or the line has only one
    or two words.
- Words pair in the order of the server's clock (the phone's can step back between two pieces), at most 10 s off the
  line, or 3 s if the line has fewer than 8 words. The server's words have
  their own instants (`spoken`, handed over in memory by the projector), so a pause inside a server line does not matter.
  Stored lines have none: their words are spread evenly. A sentence of 8 words or more that was said again within 10 s
  goes if the phone brought only that one. Another word at the same time is not evidence.
- The live lines and the upload are two transcripts of one sound, each compared with all of the server's words. Inside
  one transcript a server word stands for one voice only: of two people who say "yes" at once, one stays if the server
  wrote one. A sound uploaded twice, or two pieces that overlap, are the exception: a line is a second copy if most of
  what the server wrote of it is phrases of 5 words or more that an overlapping line already stands for, at most half
  the length of the phrase away from it. Further away it is one if at least half of it, and of another such line within
  30 s that is as late (give or take 0.75 s on the phone's clock), lies over lines of another copy. Pieces of
  an upload that follow each other, or overlap by up to 2 s, are one copy, and one copy has a sound once: a line that
  mostly says again what its own copy already has is another voice. A line with fewer words in a row goes with a second
  copy at most 10 s from it that is as late. Someone who repeats what another one says keeps his lines, also beside a
  second transcript, unless he is half the length of a phrase behind or less. If the sound was uploaded twice, that
  limit can grow by the distance between the two clocks.
  Where the scopes of the pieces are gone (past 256 lines), he also needs a pause of the other one, or another delay each
  time.
- A sound uploaded twice on two clocks 1 s apart or more can still stand twice in part: lines the transcripts word
  differently, short turns, and the ends of the copy. Beyond 10 s most of it can. The same goes for phone lines beside
  the text of a server unit that landed earlier.
- The speaker pass writes one scope on all lines and, past 256 lines, drops the old ones. It marks the uploaded lines
  (`audio_source`), so beside a marked line the others are live. Not marked: lines of recordings that had the pass
  before 2026-10-03, a line without a length or outside the recording, and a line whose mark a later join cleared. With
  no marked line at all, one offset is looked for the live lines and the upload together: past 256 lines one of the two can
  stay when the phone's clock is 4 s off or more.
- The phone's clock can run minutes off. At least two phrases of 8 words that both heard, at offsets within 5 s of each
  other, give the offset, up to 180 s (`sync_offset`). Without them there is no correction. A phone-only line can then
  sit over other speech, and a short one goes if about the same words happen to be said there. With them, a long passage
  said twice within 3 minutes can look like an offset: if the server missed one copy and the phone brought only that
  one, it goes, and the words stand once.
- A recording from which a person deleted a conversation (`deleted_spans`) lands as before: no phone line is kept. The
  phone's clock can be off and it can word things differently, so nobody can tell for sure which of its lines is the
  deleted speech. Words only the phone heard are still lost there. This holds for units that land after the deletion is
  recorded. A phone line that a landing kept before stays, unless it lies in the deleted time.
- The cost is repeats: a line that stays can repeat words of a server line next to it, up to the whole line if the server
  missed one sentence inside it. Two very different wordings of one sentence can both stay. With the phone's clock off, a
  line inside a pause on its own clock stays even if the server heard it at its real time: next to a long pause up to
  about a minute of speech can stand twice.
- A phone-only sentence of one or two words, sometimes three or four, inside a longer line both heard can still go with
  that line.
- Python admission stores each unit's pauses on its job row as `record_sound_gaps`: flat epoch pairs reaching 30 s past
  the unit. Jobs admitted before this change have no such field, so the last two conditions do not apply to them.
- Go's landing does not have this rule. While Python admission is on, a sealed recording with an upload is admitted by
  Python. A recording Go already owns stays with Go, and there a phone line can still be deleted.
- Recordings no upload joined, partial landings, and recordings whose lines something refers to (corrections, chosen
  speakers, translations, app results, note claims, cited lines) land as before.
