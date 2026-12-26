# Keep completed notes after a routine row refresh

A builder pass can refresh the Home card or encrypt the same transcript again while the owner waits for notes.
The save now checks the decoded transcript, content revision and deletion markers when the stored version changes.
All three must match. An absent field matches only another absent field.

If a competing write changes the input, its state and any pending background work survive. A generation error still
marks the attempt failed. The warning records the outcome and exception class without conversation text or identifiers.
Live recap keeps its existing save checks.

[Transaction tests](../../../tests/unit/test_conversations_v3_transactions.py) exercise refreshes, changes to each
input, a completed background pass and a generation failure.
