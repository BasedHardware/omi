# One answer for recordings with the pre-pairing mark

The Python and the Go server give the same answer for a recording that carries `pre_pairing_quarantined`: a list leaves
it out, and a direct request gets the existing 404. It can still be deleted.

When a recording is marked does not change, and no stored recording changes.

**For Support.** `early-recordings confirm` opens the marked recordings of one account after a check that they are the
owner's: see `backend/docs/runbooks/support-operator-cli.md`. It stamps `users/{uid}.early_recordings_confirmed_at`,
which `resolve_pairing_anchor` and the Go anchors read, so nothing on that account is marked again.
`early-recordings undo` closes the same recordings.

Tests: `backend/testing/e2e/test_early_recordings*.py`, `backend/tests/unit/test_support_early_recordings.py` and the
Go tests beside the readers.
