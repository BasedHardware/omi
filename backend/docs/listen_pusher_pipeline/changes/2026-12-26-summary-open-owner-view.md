# The summary written when a detail page opens uses the same view of the card as the page

Opening a recording can write its outline and its summary while the page waits (`v3/summary.stream`). Both now read the
card through `media_disclosure.read_card`, as the detail page and the list already do. Notes are written only for a card
that its own page shows with its notes, so with every line (`media_disclosure.keeps_notes`).

- Any other card gets no new outline or summary here. The answer is the stored card as its owner sees it, and the builder
  writes the next notes after it has settled the card.
- A card with nothing left to show answers "not found". One that can't be checked right now answers "poll conversation
  detail", like any other temporary failure.
- The owner can delete while the model writes. So the card is read again right before the model starts, before each title
  or section goes to the page, and inside the transaction that saves the summary (`store_summary(verify=...)`). A refused
  card is left as it was, not marked failed.
- The live recap follows the same rule and stays empty for such a card.

A card shown whole behaves as before, and its text still arrives while it is written. There is no flag, and nothing stored
is rewritten.

[Tests](../../../tests/unit/test_summary_open_cut_card.py) cover whole, partly shown, empty and unreadable cards, for
stored notes and the live recap, at each of these moments.
[One more](../../../tests/integration/test_summary_open_delete_race_firestore.py) runs the save against the Firestore
emulator.
