# 2026-12-25: a phone upload's words stay where the server has none

- A batch unit's transcript replaced every old line whose middle lies in the unit's span. Where the server had no sound,
  or wrote almost nothing, the phone's line was deleted and nothing took its place.
- When a phone upload joined the recording (`sync_recorded_end_at` is set; a late live line sets it too),
  `replace_record` now removes an old line only if the server wrote the same words (`upload_words.replaced`). A line
  stays whole if any of these is true:
  - the server lacks at least 5 of its words in a row, or more than half of them (two characters of a script without
    spaces count as a word);
  - it was said, by its middle or for at least 1 s, while the server had no sound, and the server lacks any of its words;
  - it has one or two words, and no server line said at that time (3 s either way) has them.
- Words pair in order, at most 10 s off the line, and each server word only once. So a "yes" or a phrase said again later
  is not taken for a repeat. Another word at the same time is not evidence either.
- The phone's clock can run tens of seconds off. Phrases both transcripts hold give the offset (`sync_offset`). Without
  such phrases there is no correction, and the line stays.
- The cost is repeats: a line that stays can repeat words of a server line next to it.
- A line whose words the server wrote inside a span the person deleted goes, at any clock offset.
- Python admission stores each unit's pauses on its job row as `record_sound_gaps`: flat epoch pairs reaching 30 s past
  the unit. Jobs admitted before this change have no such field, so the second condition does not apply to them.
- Go's landing does not have this rule. While Python admission is on, a sealed recording with an upload is admitted by
  Python. A recording Go already owns stays with Go, and there a phone line can still be deleted.
- Recordings no upload joined, partial landings, and recordings whose lines something refers to (corrections, chosen
  speakers, translations, app results, note claims, cited lines) land as before.
