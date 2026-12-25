# Installed apps read what an owner kept of a recording

The integration list and search use the
[visibility rule](../audio-custody-and-playback.md) of the shared link, so an app gets the words an owner kept,
with a blank title and overview when something was cut.

- `visible_cards` in `utils/conversations/media_disclosure.py` applies the rule to a page. It reads all sources and
  deletion markers of the page once and gives the same result as the shared link, card by card.
- If a source or a marker cannot be read, both endpoints answer 503 with `Retry-After`, not a shorter list.
- The list replaces hidden rows with older ones, using at most five reads for one page.

No flag or data rewrite. See `tests/unit/test_integration_deleted_pieces.py`.
