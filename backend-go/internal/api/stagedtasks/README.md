# Staged-task routes

`TestProjectionUsesTerminalEvidenceAndCanonicalPrecedence` covers legacy suppression by terminal evidence, canonical precedence, relevance order and timestamp fallback.

`TestSuggestedSuppressesBySemanticIdentityAndExpiresOldRows` covers override and terminal suppression, duplicate identity and the fallback expiry boundary.

## Screen admission

`screen-admission` is a separate full-mode unit. The stop switch precedes
the macOS build floor (12435 by default). Python's eligibility query tests
only `completed == true`, even on hidden, locked or deleted tasks. It uses
the single-field index and stops after one match. A cold poll costs three
Firestore reads in Go versus four in Python, a warm one costs one versus
three. Recording platform activity adds two in either runtime.

`TestScreenAdmissionPython` in cmd/apidreplay checks the lease, typed refusal,
activity writes, eligibility cache and TTL against the base Python app.
Extract `cmd/apidreplay/testdata/screen-admission.tar.gz` into an empty directory
and use the [recorder](../../../parity/port_goldens/README.md) with
`--unit screen-admission --dir <directory>` to refresh. Include MANIFEST.json
when repacking. No model credentials or SQL tables are used.
