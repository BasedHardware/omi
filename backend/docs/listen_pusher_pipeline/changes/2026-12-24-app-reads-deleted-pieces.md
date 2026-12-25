# Installed apps read what an owner kept of a recording

The integration list and search check every conversation for deletions before they answer. A conversation no deletion
touches comes back as stored. If a deleted interval reaches it, an app gets the words the owner kept, with a blank title
and overview, by the [visibility rule](../audio-custody-and-playback.md) of the shared link.

- `visible_cards` in `utils/conversations/media_disclosure.py` applies the rule to a page and reads all sources and
  deletion markers in batches.
- By time: a deleted interval overlaps the conversation or one of its lines. Times that cannot be checked count as
  touched.
- By origin: an app gets nothing of a conversation if one of its recordings, or anything merged into it or into one of
  them, was deleted, erased, locked or hidden. The same if the conversation does not say what it was merged from. The
  times do not matter here.
- What a merge removes itself is not a deletion: it leaves no marker, or one that names the merged conversation.
- If a source, a marker or the account of an untrusted clock cannot be read, both endpoints answer 503 with
  `Retry-After`, and the conversation is back once the reads work again.
- The list replaces hidden rows with older ones, using at most five reads for one page.

No flag or data rewrite. See `tests/unit/test_integration_deleted_pieces.py`.
