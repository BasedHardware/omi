# Keep the latest title when a notes write retries

If the owner clears a title between two Firestore attempts, the second attempt used to carry the
old name into the saved notes. Each attempt now starts with the generated fields and applies the
owner edits it just read. The model and encryption still run once.

The [transaction tests](../../../tests/unit/test_conversations_v3_transactions.py) cover clearing
the name and choosing a new one. The change ships with the backend without a flag or data migration.
