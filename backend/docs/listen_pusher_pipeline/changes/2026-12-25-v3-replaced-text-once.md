# V3 shows each word once when the server's text replaces the phone's

A recording first carries the phone's words. The server's transcript of the same audio can replace them later, with
new line ids and other line breaks. An open card is rebuilt from the new lines. A finished card never loses a stored
line, and it knew a new line only by its id or by nearly the same whole text. So a late transcript that lands after
the card finished added every word a second time, and a line across the card's edge became a small card of its own.
This matters most for people whose builder was parked: their waiting recordings all change after their cards were made.

## Change

`utils/conversations/v3/replaced_text.py`, in [Recording-derived conversations v3](../conversations-v3.md#recording-derived-conversations-v3):

- The builder compares a recording's lines with the card's stored lines that no loaded recording holds any more, in
  the time a recording it could read claims. Words are aligned in order. Matching words are the same speech where the
  two texts time them within 3 s, or where the speech, up to the next silence of 3 s, lasts longer than its two times are
  apart: said again, it would start after it ended. Words that the new text has at both times are said twice. Each
  stored word answers for one new word, also across recordings that follow one another.
  Only recordings of the same moment, as from two devices, share an answer. The card's own append check no longer finds
  a stored line that was compared here by its text again, so a sentence said twice stays twice.
- A line does not say where a silence inside it lies, so a word in it can stand anywhere the silence allows. The first
  and the last word have a sure time, and they decide. In doubt the words show twice.
- A run of six or more shown words, or nearly a whole line, is not added. Words beside such a run are not added either
  when they sound like the card's own words at that moment ("con venience" and "convenience"). A number in
  digits is always added.
- All other words are added, even one or two: a "not", an amount or a time the phone missed, a "yes" said again, or
  a different sentence between two repeated ones.
- A line the card shows in full stays with that card, also when the server times it past the card's end. That holds
  for a deleted card too: its last words no longer come back as a small card.

Stored lines are never changed or removed.

## Limits

- The stored wording wins where two words are spelled alike, even where the server heard better or the opposite: "can"
  stays although the server heard "can't", "safe" although it heard "unsafe".
- Where the two texts time the same speech more than 10 s apart, or a short piece of speech between two silences more
  than 3 s, the words show twice, as before this change. So does speech more than 3 s off in lines with long silences,
  and a line that one text ends several seconds late. A guess at that difference from repeated phrases, or from what
  was said before or after a silence, hid sentences people really said again.
- A sentence said twice shows once where the card has only one of the two sayings, the new text only the other, and
  nothing tells them apart: they start within about 3 s; or one text's clock is off by about the time between them; or
  they stand in a line with a long silence and neither at its end.
- A sentence said again within 10 s across a reconnect can be taken for a copy by the older rule for two recordings of
  one talk (`sync_repeats`), as on every new card. The doubled words hid that here before.
- In talks full of repeated sentences a later pass can add a line once more. It happens once, and drops nothing.
- Thai, Lao, Khmer and Burmese are written without spaces, so an added piece can start or end inside a word.
- A small word the phone missed is added as a short line of its own, beside the stored one.
- Where the phone misheard a third of the words, many server lines do not match and are still added.
- "Fifty" and "fifteen" are spelled alike too. Only numbers in digits are never taken for one another.
- A line that a recording still holds is not compared. Nor is one of a recording that is gone or cannot be read, unless
  another recording claims the same time.
- When its owner deleted a card, the same sentence said again within about 3 s of its end is not shown.
- Cards that already show words twice are not repaired.
- A new line above a corrected one, even a single word, hides the corrections of that card, as before this change. The
  stored corrections are kept; reading them by line id is a separate change.

`CONVERSATIONS_V3_REPLACED_TEXT_ONCE=off` restores the old behaviour for later passes. No data rewrite.
Each pass that hides or trims lines logs `event=v3_replaced_text_once hidden=N trimmed=N`, without ids.
See `tests/unit/test_conversations_v3_replaced_text.py`.
