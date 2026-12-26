# Keep completed notes after a routine row refresh

A builder pass can refresh the Home card or encrypt the same transcript again while the owner waits for notes.
The save now checks the decoded transcript, content revision and deletion markers when the stored version changes.
All three must match. An absent field matches only another absent field.

If a competing write changes the input, its state and any pending background work survive. A failed refresh keeps a committed
note ready. With no note, an exhausted pass exposes manual retry. The warning records the outcome and exception class without conversation text or identifiers.
Live recap keeps its existing save checks.

Opening a conversation, pending background work and a claimed retry all require the current transcript edits.
Each checks the edited words again during the save. If the edits cannot be read, an existing note stays ready.
If an earlier note no longer covers the conversation, opening it again can refresh it once the edits are available.

Open, background processing and the automatic retry queue share two consecutive attempts on the same source
words. A reservation survives process restarts. Edits, translations, speaker labels and timestamp formatting
cannot renew it. The sweep also honours an earlier claim on the same generation. An old unversioned
fingerprint carries its outstanding attempts into the first reservation. A successful write resets the budget.
The owner's explicit retry bypasses the limit without resetting it on failure.

Each transaction attempt starts from the generated draft and applies the current owner changes. Open sends
the committed projection in the final frame. A read failure on Retry cannot substitute the original speech.

[Transaction tests](../../../tests/unit/test_conversations_v3_transactions.py) exercise refreshes, changes to each
input, a completed background pass and a generation failure.
