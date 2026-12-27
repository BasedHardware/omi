# The builder checks deletion markers by time

Until now a deletion marker stopped a card by its id, and one refused save could stop every new conversation of the
account.

- Recordings that speak in the minutes of a deleted conversation are held together, for 24 hours at a time, and
  everything else goes on. The builder lease remembers those minutes (`v3_refused_talks`).
- New markers keep when the conversation ended (`finished_at`) and that the builder made it (`v3_derived`). The load
  reads the markers of the time of the waiting recordings, so the first pass knows them too.
- A recording that still goes on shows its other speech and is held when it ends. Its card does not claim the deleted
  minutes, neither their words nor their sound. A shared link to such a card shows its words without the notes.
- A recording that waits for nothing any more is planned without those minutes.
- Speech at other times is planned as before, from its first second after the deleted conversation on, and also from a
  recording whose own deletion mark (`deleted_spans`) is complete.
- A conversation that waits longer than two days is counted in `omi_conversations_v3_deleted_talk_waits_total` by how
  long the sound of its recordings stays.

Markers from before this change have no end and count only near their start. Steps and exact rules:
[conversations v3 runbook](../../runbooks/conversations-v3.md).

Nothing is erased. Roll back by revert: old code ignores the new lease field and releases held recordings after a day.
