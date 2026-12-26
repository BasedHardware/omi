# Keep completed notes after a routine row refresh

A builder pass can refresh the Home card or encrypt the same transcript again while the owner waits for notes.
The save now checks the decoded transcript, content revision and deletion markers when the stored version changes.
All three must match. An absent field matches only another absent field.

If a competing write changes the input, its state and any pending background work survive. A failed refresh keeps a committed
note ready. With no note, an exhausted pass exposes manual retry. The warning records the outcome and exception class without conversation text or identifiers.
Live recap keeps its existing save checks.

Opening a conversation, pending background work and a claimed retry all require the current transcript edits.
Each checks the edited words again during the save. If the edits cannot be read, an existing note stays ready.
An existing stream can refresh an earlier note once the edits are available.

Open, background processing and the automatic retry queue share two consecutive attempts on the same source
words. A reservation survives process restarts. Edits, translations, speaker labels and timestamp formatting
cannot renew it. The sweep also honours an earlier claim on the same generation. An old unversioned
fingerprint carries its outstanding attempts into the first reservation. A successful write resets the budget.
The owner's explicit retry bypasses the limit without resetting it on failure.

Each transaction attempt starts from the generated draft and applies the current owner changes. Open sends
the committed projection in the final frame. A read failure on Retry cannot substitute the original speech.

[Transaction tests](../../../tests/unit/test_conversations_v3_transactions.py) exercise refreshes, changes to each
input, a completed background pass and a generation failure.

A title alone doesn't count as a note. Empty output keeps the prior note and consumes the reserved attempt.
A concurrent owner clear invalidates any cached or generated draft containing the old text. A successful
Open can settle a processing card when no worker is owed. Foreground takeover retains the background
charge. Only a yield before dispatch can return a reservation. New reservations write both the speech key
and the previous worker's full projection hash. Older binaries cannot enforce this limit on their own.

Older handwritten overviews have no sections field. Open and background work leave those notes alone
and check the stored shape again at commit. A note whose sections list is empty still has the field.
An optional language rewrite reserves another call against the same source and lease. When no reservation
remains, the original model response stands. Admission for the service gateway precedes the Open reservation.

Roll out this counter to every writer first. Do not enable a new repair trigger during that rollout.
A normal detail read of a completed or failed card keeps its stored state. Some released phones first
show the transcript and never request a stream. A separate change can start durable work on those cards
once all writers enforce the limit. Roll that trigger back first, leaving counting in place. Rolling back
the counter itself restores the previous uncounted Open path. The two-call limit does not hold in a mixed fleet.
