# Keep recordings hidden when an older update finishes late

[Conversation lifecycle](../conversation-lifecycle.md) now checks the stored recording marker when accepting a processing result or a replacement. A reprocess checks again before generating notes. A refused attempt ends without scheduling follow-up work. Existing guarded replay and operator undo paths remain separate. This applies without a rollout flag.

The loopback Firestore cases in `backend/tests/integration/test_recording_updates.py` exercise delayed and repeated writes.
