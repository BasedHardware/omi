# Conversation privacy writes

Python commits now rotate the owner's batch privacy token for recording cuts, send blocks,
erasure, lock, quarantine, protection, sharing and capture trust changes. Ordinary claims
updates stay outside this fence. Sync and projection omit unchanged authority values from
masked writes using the revision already checked by the transaction.

This writer change enables no readers or flags. Go writers share the same 20-field contract in this change. The
[Firestore tests](../../../tests/integration/test_bpp_generation_fence_emulator.py) cover
atomic rotation, failed commits and post-commit invalidation.
