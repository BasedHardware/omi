# Bound the conversation-created scan

A temporary pause leaves the card pending. A [reconcile task](../conversations-v3.md) can continue past a full
page of pauses without revisiting the same cards. The worker checks the delivery window again at claim and send.

No flag or migration is required. Older workers ignore the optional cursor. Upgrade the workers and rollback
image before relying on pause preservation across versions.

The [emulator tests](../../../tests/integration/test_conversations_v3_sync_custody_firestore.py) cover the page
limit and expiry. The [delivery tests](../../../tests/unit/test_conversations_v3_created_delivery.py) cover resumption.

A background reconcile task may carry `created_after`, the last document ID scanned for conversation-created deliveries.
The next scan starts strictly after that ID. A fresh wake starts from the beginning. Each scan reads at most four pages
of eight pending cards and selects at most eight for claim. Delivery expires seven days after `finished_at`.
