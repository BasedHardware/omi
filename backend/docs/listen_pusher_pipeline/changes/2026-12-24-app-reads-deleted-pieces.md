# Installed apps read what an owner kept of a recording

The integration list and search use the [visibility rule](../audio-custody-and-playback.md) of the shared link on every
conversation that something deleted touches. An app gets the words the owner kept, with a blank title and overview when
something was cut. A conversation no deletion touches comes back as stored.

- `visible_cards` in `utils/conversations/media_disclosure.py` applies the rule to a page and reads all sources and
  deletion markers in batches.
- By time: a deleted interval overlaps the conversation or one of its lines.
- By origin: a recording of the conversation, or something merged into either, was deleted, erased, locked or hidden.
- What cannot be checked counts as touched.
- A merged conversation is hidden from apps if the owner deleted one of its sources on its own.
- If a source, a marker or the account of an untrusted clock cannot be read, both endpoints answer 503 with
  `Retry-After`.
- The list replaces hidden rows with older ones, using at most five reads for one page.

No flag or data rewrite. See `tests/unit/test_integration_deleted_pieces.py`.
