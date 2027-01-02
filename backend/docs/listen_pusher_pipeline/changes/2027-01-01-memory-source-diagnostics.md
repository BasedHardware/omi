# Diagnosing failed memory source checks

When owner memory verification raises `ConversationMarkersUnavailable`, look
for `memory source verification failure=` on the failed request. Each reason
has at most one example per verification call. A UUID identifies the source
document. Arbitrary legacy IDs use `conversation_id_hash` (the first 12 hex
digits of SHA-256). Correlate those only against authorized candidate keys.
A shared read can leave the ID unknown. No transcript, path, owner ID or
provider message is included.

- `undecodable_transcript` means recovery marked the source transcript unreadable.
- `damaged_deletion_evidence` identifies a recording whose cut or stored lines
  could not be decoded. It can differ from the conversation linked to the memory.
- `short_read`, `timeout`, `budget_exhausted`, `evidence_changed` and
  `read_unavailable` require read-path diagnosis. `evidence_restricted` and
  `transcript_unavailable` can reflect deliberate access or erasure decisions.

A warning alone cannot establish permanent damage. Check for a repeat on the
same revision with healthy storage and keys. Never clear a deletion or replace
unreadable speech with an empty transcript. Successful verification, including a
recovered retry, emits no diagnostic.

The 503 response and disclosure checks are unchanged. No flag, migration or
new reads. Reverting removes the diagnostic. Synthetic coverage lives in
`tests/unit/test_owner_list_sources.py` and `tests/integration/test_reader_source_state.py`.
