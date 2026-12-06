# Notes stop assigning transcript speaker identities

Notes retain their participant entries and can still update corroborated contact
identifiers in the notes transaction. Participant speaker bindings no longer
assign identities to transcript segments. For transcript segments included in
a notes rewrite, the transaction clears historical `notes_inferred` assignments
without manual protection and reapplies the current manual receipt. Existing
voice labels are preserved.

The change applies when deployed, with no new flag. Regression coverage in
`backend/tests/unit/test_notes_provisional_identity.py` covers participant and
contact persistence, historical label cleanup, and preservation of manual and
voice decisions. [PR #26575](https://github.com/BasedHardware/omi/pull/26575)
