# A merge whose notes fail keeps its sources

When the notes step of a user merge raised, the merge logged it, marked the merged conversation completed and went on
to delete the sources, so the user was left with one empty conversation. The step now fails the merge while no source
has been touched. The existing failure handling removes the half-made target and gives the sources back: directly, or
through the durable merge job's recovery. No flag or environment change.

Evidence: `tests/unit/test_merge_created_webhook.py`.
