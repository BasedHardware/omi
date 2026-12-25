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
- Words pair in order, at most 10 s off the line, or 3 s if the line has fewer than 8 words. The server's words have
  their own instants (`spoken`, handed over in memory by the projector), so a pause inside a server line does not matter.
  Stored lines have none: their words are spread evenly. A sentence of 8 words or more that was said again within 10 s
  goes if the phone brought only that one. Another word at the same time is not evidence.
- The live lines and the upload are two transcripts of one sound, each compared with all of the server's words. Inside
  one transcript a server word stands for one word only: of two people who say "yes" at once, one stays if the server
  wrote one. The speaker pass writes one scope on all lines and, past 256 lines, drops the old ones; it marks the
  uploaded lines (`audio_source`), so beside a marked line the others are live. In recordings without marks, overlapping
  lines that say the same for 8 words or more, and for over half of what they share with the server, are one sound
  transcribed twice.
- The phone's clock can run minutes off. At least two phrases of 8 words that both heard, at offsets within 5 s of each
  other, give the offset, up to 180 s (`sync_offset`). Without them there is no correction. A phone-only line can then
  sit over other speech, and a short one goes if about the same words happen to be said there. With them, a long passage
  said twice within 3 minutes can look like an offset: if the server missed one copy and the phone brought only that
  one, it goes, and the words stand once.
- Deleted speech: a line that overlaps the deleted time goes, as without an upload. So does a likely copy, with at least
  half of its words, in order, in a stretch of the deleted speech: within 5 s of the deleted time, or up to 180 s off if
  the phone's clock could not be checked. The deleted speech is what the server wrote there and what the recording still
  stores there. With an unchecked clock a line of one or two words within 5 s goes whatever it says, and so do many short
  phone-only phrases near a long deletion. A deleted line can come back if the clock could not be checked and fewer than
  half of the words are the same. The other lines around a deletion stay.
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
