# Conversation deletion and historical memory sources

The [conversation deletion path](../conversation-lifecycle.md#conversation-deletion-owner-scan-switch)
checks historical memory sources on a cascading owner deletion. Rejected and ended rows follow
their last conversation. The deletion transaction supplies the joined source IDs so that one
pass covers a recording and all of its retained fragments. The developer route records a cascade
before releasing its memory gate, even when the raw row still awaits audio cleanup. A row the person wrote or edited stays unchanged in those states.
An active hold stops the operation. A merge keeps the source, and its marker records that choice.
The existing historical index switch still controls the scan optimization. No new rollout flag.

The Firestore tests in `tests/unit/test_memory_retraction_source_index.py` cover the source check,
cache invalidation and the first scan after an index format change.
