# New framed merge copies use private storage

The [original merge fix](2026-12-26-merged-framed-audio.md) let `backend-sync` write regional
objects and reserve and publish Firestore routes even after framed capture rolled back to zero.
Effective production write permissions were unverified. The [custody contract](../audio-custody-and-playback.md#durable-audio-outbox-default-on)
now keeps new merge media and manifests in private cloud sync storage. Framed rollout stays at zero.

With regional discovery enabled, a retry can reuse a verified regional receipt from an older worker.
An unfinished regional reservation blocks the merge and preserves the sources. See the
[rollback runbook](../../runbooks/audio-durable-outbox.md) for remaining access requirements.

[Merge tests](../../../tests/unit/test_merge_carries_raw_audio.py) forbid route reservation and
publication, check both retry states, and verify object counts and playback after two merges and
source deletions with standard and enhanced protection.
