# An export leaves out the second copy of deleted words

One phone can hold the same speech in two recordings, for example live and synced later. The owner's deletion marks
one of them. The builder hides the copy from the conversations, but the account export writes the stored recordings,
so it still contained the copy. Support's archive is made of the same export.

- `utils/conversations/deleted_copies.py` cuts those lines from a raw recording in the export. It uses the builder's
  rule, which moved unchanged from `outline.stretches` to `utils/conversations/v3/same_speech.py`, and
  `sync_repeats.hide` for device-sync lines.
- Where the deleted words are no longer stored, every line the same phone recorded at that time counts as a copy.
- A deleted part that cannot be read hides every line of its time, and the export says `export_complete: false`.
- A line that a living conversation shows stays.
- The sound of a recording that lost a line this way is left out too, as for a recording with its own deleted part.

Cost: one light query per export over the person's recordings, and one read of each recording with a deleted part
near an exported line. Nothing is written.
