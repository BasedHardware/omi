# Keep a merge that wins during Undo

The [optional owner DELETE precondition](../conversation-lifecycle.md#conditional-owner-deletion)
protects a surviving ID that gained another conversation after confirmation. Both the
immediate delete and deferred acceptance check the revision in the transaction that hides
the row. An interrupted delete with no durable job can continue under the same consent and
hold checks. A hold still prevents physical erasure.

There is no flag. Before enabling any client, verify every serving version enforces the
header and every proxy forwards it without selecting one of several values. During rollback
keep the check or block conditional requests. Older servers may ignore the header, and
clients that omit it remain exposed to the race.

The [wire tests](../../../tests/unit/test_conversation_delete_wire_contract.py) cover
authorization and precision. The [acceptance tests](../../../tests/unit/test_conversation_delete_accept.py)
cover receipt scope and lost replies. The [emulator tests](../../../tests/integration/test_card_delete_atomic_firestore.py)
exercise both commit orders and size retries.
