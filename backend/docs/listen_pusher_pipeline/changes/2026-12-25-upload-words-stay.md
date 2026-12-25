# 2026-12-25: a phone upload's words stay where the server has none

- A batch unit's transcript replaced every old line whose middle lies in the unit's span. Where the server had no sound,
  or wrote almost nothing, the phone's line was deleted and nothing took its place.
- When a phone upload joined the recording (`sync_recorded_end_at` is set; a late live line sets it too),
  `replace_record` now removes an old line only if the server wrote about the same words (`upload_words.replaced`). A
  line stays whole if any of these is true (two characters of a script without spaces count as a word):
  - the server lacks at least 5 of its words in a row, or more than half of them, or more than a third if the line has
    fewer than 8 words;
  - the server wrote less than three quarters as many words in the time of the line;
  - the server had no sound for the whole line;
  - the server had no sound for at least 0.3 s of it, and lacks any of its words, or the line has only one or two words.
- Words pair in order, at most 10 s off the line, or 3 s if the line has fewer than 8 words. Of the lines of one
  transcript, each server word stands for one only. So a "yes" or a phrase said again more than 3 s later is not taken
  for a repeat. A sentence of 8 words or more is, if it was said again within 10 s and the phone brought only that one.
  Another word at the same time is not evidence.
- The phone's clock can run tens of seconds off. Phrases of 8 words that both transcripts hold give the offset
  (`sync_offset`). Without them there is no correction. A phone-only line can then sit over other speech, and a short one
  goes if the same words happen to be said there. With them, a long passage said twice within 3 minutes can look like an
  offset: if the server missed one copy and the phone brought only that one, it goes, and the words stand once.
- The cost is repeats: a line that stays can repeat words of a server line next to it. Two very different wordings of one
  sentence can both stay.
- A line with four of five words of a sentence the person deleted goes, up to 180 s off it. So does a line of three or
  four words if all of them are in the deleted words in a row. If the person said a deleted sentence again soon, and only
  the phone heard it, it goes too.
- Python admission stores each unit's pauses on its job row as `record_sound_gaps`: flat epoch pairs reaching 30 s past
  the unit. Jobs admitted before this change have no such field, so the last two conditions do not apply to them.
- Go's landing does not have this rule. While Python admission is on, a sealed recording with an upload is admitted by
  Python. A recording Go already owns stays with Go, and there a phone line can still be deleted.
- Recordings no upload joined, partial landings, and recordings whose lines something refers to (corrections, chosen
  speakers, translations, app results, note claims, cited lines) land as before.
