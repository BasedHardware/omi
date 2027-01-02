# One shared card read before writing notes

The notes written when a card opens (`v3/summary.py`, `historical_summary.py`) now use the same card read as the
summary builder: `media_disclosure.admit_text` before the notes and `refuse_deleted_text` right before the save. See
[the rebuild rule](2026-12-25-rebuild-of-a-cut-card.md) for what that read decides.

- A card the builder would settle without notes is settled the same way. The stream ends with its existing
  `Summary unavailable` error frame, and `summary/open` answers the existing 502 `summary_unavailable`.
- A card that could not be read stays as it is and can be opened again. `summary/open` answers its retryable 503 and
  gives the rate-limit slots back when nothing ran.
- A live recap never changes the state of its card.

No flag or data rewrite. See `tests/unit/test_notes_card_read.py`.
