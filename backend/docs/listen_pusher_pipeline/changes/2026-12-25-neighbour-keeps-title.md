# A deletion no longer takes the title and summary of the conversation beside it

`release_claims` leaves a permanent deleted span on the recording. `media_disclosure` hid the title and summary of
every living conversation whose time touches such a span, on every read, and nothing owed that conversation new notes.

`backend/database/conversations_v3_beside_deletion.py` now looks once at each living conversation on the same
recordings, right after the claims are released:

- **The deletion cuts into its time.** Lines that touch deleted time leave its stored transcript (the reader already hid
  them). Title, summary, app results and other text made from them are removed, and the notes pass writes title and
  summary again from the lines that remain. A media, background or very short conversation gets a title from its own
  first words. The old text is never reused: one outline names all conversations of a stretch, and nothing stored
  proves which words a title came from.
- **Its time is untouched.** It keeps both. Only a title that holds a word of the deleted conversation, and none of its
  own, is written again.
- **Its notes were already written again after an earlier deletion**, and it loses no line now. It keeps both.

New fields, none of which holds text:

| Field | On | Meaning |
|---|---|---|
| `v3_clean_of_deletions` | conversation | Deletions whose words are in none of its text. The reader shows title and summary beside these only. |
| `v3_beside_deleted_spans` | recording | Deleted time heard by another device of the neighbour. The outline skips it like `deleted_spans`. Sound and readers ignore it. |
| `v3_deleted_line_ids` | recording | Deleted lines inside time a neighbour owns, which no deleted span covers. The outline skips them. |

Locked, backfilled, private and Go-finalized conversations, and long transcripts stored in parts that would lose a line,
are skipped and stay hidden as before. A failed write also leaves the conversation hidden and is counted as
`omi_fallback_total{from="rewrite",to="hidden"}`. A deletion under a legal hold releases no claim, so nothing here runs.

Conversations hidden by earlier deletions stay hidden until such a deletion is repeated or another one touches them.
There is no flag and no backfill. Tests: `backend/tests/unit/test_conversations_v3_beside_deletion.py`.
