# V3 shows each word once when the server's text replaces the phone's

A recording first carries the phone's words. The server's transcript of the same audio can replace them later, with
new line ids and other line breaks. An open card is rebuilt from the new lines. A finished card never loses a stored
line, and it knew a new line only by its id or by nearly the same whole text. So a late transcript that lands after
the card finished added every word a second time, and a line across the card's edge became a small card of its own.
This matters most for people whose builder was parked: their waiting recordings all change after their cards were made.

## Change

`utils/conversations/v3/replaced_text.py`, in [Recording-derived conversations v3](../conversations-v3.md#recording-derived-conversations-v3):

- The builder compares a recording's lines with the card's stored lines that no loaded recording holds any more.
  Words are aligned in order, at most 10 s apart. Each stored word answers for one new word.
- A run of six or more shown words, or nearly a whole line, is not added. Where two recognisers disagree on a few
  words inside such a run, the stored wording stays.
- All other words are added. A short line the card has no words for is added too, so "yes" said again is kept.
- A line the card shows in full stays with that card, also when the server times it past the card's end. That holds
  for a deleted card too: its last words no longer come back as a small card.

Stored lines are never changed or removed, so hand-made corrections and speaker names stay on them.

## Limits

- The stored wording wins even where the server heard better.
- Where the phone misheard a third of the words, many server lines do not match and are still added.
- Cards that already show words twice are not repaired.

`CONVERSATIONS_V3_REPLACED_TEXT_ONCE=off` restores the old behaviour for later passes. No data rewrite.
Each pass that hides or trims lines logs `event=v3_replaced_text_once hidden=N trimmed=N`, without ids.
See `tests/unit/test_conversations_v3_replaced_text.py`.
