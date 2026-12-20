# Keep room for conversation lifecycle writes

SCA-2520 covers integration create and summary lease acquisition, v3 source claims,
on-open Notes and a single large atomic turn. See the [storage and rollback
contract](../conversation-lifecycle.md#oversized-conversations). New writes are
off by default. Replay the boundary, delivery and deletion cases with
`tests/integration/test_conversation_headroom.py` on a loopback Firestore emulator.
Serving counts and production readback remain separate acceptance checks.
