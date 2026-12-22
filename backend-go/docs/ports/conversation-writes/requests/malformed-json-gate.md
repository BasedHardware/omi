# Malformed JSON reaches the account gate first

The attached Python recording, `conversations-write-cw-summary-malformed.json`,
is a new case from the hardening pass. It reproduced byte for byte twice.
A 71-case replay including it passed 70 cases. The sole difference after
the standard validation-message normalization was `/cost/firestore_reads`,
zero in Python and one in Go. Both return 422 at body offset 11.

FastAPI rejects invalid JSON before resolving dependencies. The apix shell
checks the account marker before reading the body or entering the unit.
There is no unit-level way to remove that read while preserving GateEnforced.
Please decide whether to introduce a shared JSON syntax check before the
gate or approve the extra read. The ordering also determines which status a
deleting account sees. Keep this fixture for that decision and replay it
with the corpus when resolved. TestValidationDetails covers the offset in Go.
