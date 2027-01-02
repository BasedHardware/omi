# Source checks for action item IDs

When a deletion prevents an account-wide clearance, a large completion bucket can require many serial transcript reads. For more than 30 remaining sources, the filtered ID list uses the same live card checks as daily recaps. It checks at most 500 cards together, reading metadata in batches of 50. Only unchanged cards clear verification from metadata. Uncertain cards, locks, aliases and redirects still use the full reader. A small, complete marker query preserves merge evidence. A full query window requires the usual per-ID groups.

The existing deadline and document budget apply to both passes. If a full check is necessary for many cards, both passes can consume more reads. A failed check still returns 503 so clients keep local tasks. Source failures log the phase, counts, elapsed time and reason without identifiers or content.

This ships with the Python backend and needs no flag, index or data change. Revert the change to restore the previous reader. See [HTTP budget tests](../../../tests/unit/test_owner_list_sources.py) and [Firestore disclosure tests](../../../tests/integration/test_reader_source_state.py).
