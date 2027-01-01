# The enrichment callback uses the same card read as the notes

`enrichment/callback.py` and its frozen legacy copy in `sync/legacy_segment_core.py` now read the card with
`media_disclosure.admit_text` before the notes, with a second read right before the save. The shared part is
`enrichment/card_read.py`. See [the notes written on open](2026-12-29-open-notes-card-read.md) for the same read there.

- A card the summary builder would settle without notes is closed: its status edge completes, a processing hold is
  finished without a snapshot, and the delivery settles as `hold_skipped`, so it takes no empty-output strike.
- A card that could not be read keeps its obligation. The delivery is deferred as `card_unreadable` for two minutes at a
  time, and hourly after six hours until the existing 72-hour limit, like the other stuck reasons. Without a delivery
  context the callback raises the existing `FirstSummaryCallbackPending`; the legacy direct path answers that by marking the outbox.
- A recording source gets no notes, so its short path is unchanged and makes no extra read.
- The display title given to a held row no longer drops the row's creation time, which the card read needs.

No flag or data rewrite. See `tests/unit/test_callback_card_read.py`.
