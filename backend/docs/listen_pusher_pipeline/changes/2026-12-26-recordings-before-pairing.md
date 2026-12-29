# One answer for recordings with the pre-pairing mark

The Python and the Go server give the same answer for a recording that carries `pre_pairing_quarantined`: a list leaves
it out, and a direct request gets the existing 404. It can still be deleted.

When a recording is marked does not change, and no stored recording changes.

**For Support.** `early-recordings open` opens the recordings a list names, after a check that they are the owner's:
see `backend/docs/runbooks/support-operator-cli.md`. Each one carries `early_recording_opened` in place of the mark.
There is no switch for a whole account. The rule in `pre_pairing_quarantine.py` and the Go reader skip the date check for
that recording only; a card is open exactly while all of its recordings are, and the builder keeps it that way.
`early-recordings undo` closes them again.

Tests: `backend/testing/e2e/test_early_recordings*.py`, `backend/tests/unit/test_support_early_recordings.py` and the
Go tests beside the readers.
