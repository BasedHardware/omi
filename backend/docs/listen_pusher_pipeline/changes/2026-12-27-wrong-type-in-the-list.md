# Keep the apps' list when a stored field has the wrong type

`GET /v1/conversations` checks its whole answer against `List[Conversation]`. One stored value of the wrong type, for
example a title that is a number, failed that check. The list then answered 500, so one card hid all the others.

`prepare_app_card` now makes the same check for each card before it enters the page:

- A wrong part of the notes (`structured`) is left out. The card stays with the rest of its notes.
- For any other field, the card is left out and the page is filled up with the next one. Nobody can say what the
  absence of such a field would mean: a lock, a deletion, a recording.
- A mark that hides a card or a part of it (`HIDING_MARKS`) has to be a boolean. The model would read `0` or `'no'` as
  false, and drops the marks it doesn't declare. A card with such a mark is left out.

The stored value stays as it is. Each case records `omi_fallback_total` with `conversation_field` to `field_omitted` or
`row_omitted`. The log names our own fields, never their values.

Other readers (the developer API, integrations, tools for agents, recaps, exports) get the card as before. They have
their own shapes, and some of them can show a card that this list can't.

Not covered: a wrong value inside a line of a transcript, a wrong `created_at`, by which the list is ordered, and the
list with `OMI_LIST_PAGE_WALL_BUDGET_ENABLED` off. Checking every line would cost each list more than it is worth.

Go doesn't serve lists yet. It still answers 500 for such a page.

See `tests/unit/test_list_wrong_type.py`.
