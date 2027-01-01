# Keep neighbouring cards apart, and notes in the owner's language

Three builder and notes faults from one owner's December cards. Each fix has its own kill switch, on by default.

**Outline bleed** (`CONVERSATIONS_V3_OUTLINE_TAIL_BLEED_GUARD`). A paid outline was stretched over speech that began a
new card after a published one (or grew onto a held stretch before it finished), so unrelated speech took its
neighbour's title and line. Those stretches now buy a fresh outline. A fragment left beside a published card is named
only by an outline topic that starts on its own lines. An outline-only overview is replaced together with its title.
An open card that grows still reuses its paid outline while open.

**Early lock** (`CONVERSATIONS_V3_OPEN_CAPTURE_HOLD_VISIBLE`). A pass that loaded the next capture before its
transcript landed cleared its pending mark, so the pass that locked the earlier card could not see it. The mark now
stays until the end of the existing capture hold. The 15-minute wait and the 3-minute gap are unchanged, the deadline
never moves and no wake is added: after it, the next pass or the sweep clears the mark.

**Notes language** (`CONVERSATION_NOTES_LANGUAGE_RETRY_ENABLED`). One-shot notes owed in a Latin-script language with
more than 25% of at least 20 letters in another script are rewritten once. A failed rewrite keeps the first notes.
`omi_notes_refactor_results_total{check="output_language"}` counts `repaired`, `accepted_with_problems` and `error`.

Synthetic checks: [outline](../../../tests/unit/test_conversations_v3_tail_bleed.py),
[hold](../../../tests/unit/test_conversations_v3_open_capture_visible.py) and
[language](../../../tests/unit/test_notes_language_repair.py).
