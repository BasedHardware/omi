# Related tasks when Pinecone throttles a query

During notes extraction, an SDK query 429 used to look like an empty result.
The worker now rechecks up to eight task IDs from the owner's existing eligibility
probe in one projected Firestore batch with a one-second timeout and no retry.
It offers only open, visible descriptions mentioned as complete multiword phrases
in the first 8,000 characters. The seven-day cutoff and current and merge-source
exclusions still apply. Paraphrases and tasks outside that page can be missed.

No extra Pinecone call, flag, or quota change. A failed read or no match leaves
notes processing running without related tasks. Watch `omi_fallback_total` for
`conversation_notes` and `provider_429`, with destination `dedup_probe` for
partial context or `none` for empty context. Revert the change to restore the
previous empty result on throttling.

[Provider tests](../../../tests/unit/test_action_item_dedup.py)
[Context tests](../../../tests/unit/test_notes_task_context.py)
