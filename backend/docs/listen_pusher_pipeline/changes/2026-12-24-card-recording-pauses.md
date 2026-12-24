# Keep notes on conversations made from several recordings

Each recording claims a [card](../audio-custody-and-playback.md) from its first line to its last, so
a pause between two recordings has no claim. Detail and shared reads took that pause for withdrawn
speech and returned a blank title and notes. The pause now counts as covered when no deletion, line or
other conversation's claim touches it. A hole inside one recording's own claims still withholds the notes.

- An owner also sees the whole card when a live conversation of theirs claims part of a line. Shared links stay strict.
- A claim with equal start and end no longer makes the card "not found".
- With a source that cannot be found, only a deletion that overlaps the card hides the owner's existing text.

No flag or data rewrite. See `tests/unit/test_card_recording_pauses.py` (SCA-10805).
