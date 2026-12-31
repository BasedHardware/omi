# Write notes for a card whose recording is also listed

The [v3 notes worker](../conversations-v3.md#recovery-task-origin), owner reprocess and retries
can use a listed source when it still claims this card. They check again before saving.
The whole stored transcript must fit the card and its own claims. These runs omit live tail
text. A deleted piece, a withdrawn source or a partial view cannot authorize a write.

No flag or migration is required. Reverting restores the earlier source check for pending work.
The claimed card notes and outline tests cover detail open, late words, mixed sources and retries.
