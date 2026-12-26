# V3 does not repeat a line when the server's text replaces the phone's

A recording first carries the phone's words. The server's transcript of the same audio can replace them later, with
new line ids and other line breaks. An open card is rebuilt from the new lines. A finished card never loses a stored
line, and it knew a new line only by its id or by nearly the same whole text. So a late transcript that lands after
the card finished added most words a second time, and a line across the card's edge became a small card of its own.
This matters most for people whose builder was parked: their waiting recordings all change after their cards were made.

## Change

`utils/conversations/v3/replaced_text.py`, in [Recording-derived conversations v3](../conversations-v3.md#recording-derived-conversations-v3):

- The builder compares a recording's new lines with the card's stored lines that no loaded recording holds any more, in
  the time a recording it could read claims.
- A new line is left out only when all its words, digits and signs stand there in a row, also across line breaks, and
  its first and last word are timed within two seconds (the words between them have no times of their own). It must have six or more words,
  or be the same as whole stored lines.
- Nobody else may have said them: where the other new lines around one of these stored lines hold half of its words too,
  the new line is shown. So a sentence the server heard twice is on the card stored and new, whoever said it.
- Where leaving a repeat out would make a quality guard take another line away, all new lines are shown.
- Every other line is added whole. One other word, a missed "not", an amount or a clock that is off is enough. A line is
  never cut, and no wording is taken for another one.
- A line that is left out stays with that card, also when the server times it past the card's end, unless an open card
  already owns it. That holds for a deleted card too, there up to ten seconds apart for six or more words: its last
  words do not come back as a small card.

Stored lines are never changed or removed. A line its owner corrected is compared by the words it was heard with.

## Limits

- **Words still show twice** wherever the two texts differ in a word, and around new speech inside one server line. The
  rule removes repeats only where it is sure.
- **A short answer or sentence that is really said again shows once more than it was said.**
- A sentence said twice within about two seconds shows once where the phone heard only one of the two, the server only
  the other, and both wrote the same words.
- The middle words of a line are not timed. A sentence the server heard later inside one long line, with the same words
  around it, is taken for the stored one.
- The card's own older check is unchanged. It still leaves out a line of six or more words that differs from a stored
  one by a few letters, a missed "not" included.
- A line that a recording still holds is not compared. Nor is one of a recording that is gone or cannot be read, unless
  another recording claims the same time.
- Cards that already show words twice are not repaired.

`CONVERSATIONS_V3_REPLACED_TEXT_ONCE=off` restores the old behaviour for later passes. No data rewrite.
Each pass that leaves out lines logs `event=v3_replaced_text_once hidden=N`, without ids.
See `tests/unit/test_conversations_v3_replaced_text.py`.
