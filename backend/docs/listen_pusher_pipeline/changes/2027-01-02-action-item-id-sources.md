# Source checks for action item IDs

When a deletion prevents an account-wide clearance, a large completion bucket can require many serial transcript reads. The filtered ID list reads up to 100 sources per call and retries a slow or incomplete batch once in groups of 50. A small, complete marker query preserves merge evidence. A full query window requires the usual per-ID groups.

The reader still verifies transcript contents, backing recordings, claims and cuts under the original deadline and document budget. A malformed inline transcript withholds its linked task. A missing transcript object or incomplete verification still returns 503 so clients keep local tasks. Failures during source verification or at the marker budget guard log the phase, counts, elapsed time and reason without identifiers or content.

This ships with the Python backend and needs no flag, index or data change. Revert the change to restore the previous reader. See [HTTP budget tests](../../../tests/unit/test_owner_list_sources.py) and [Firestore disclosure tests](../../../tests/integration/test_reader_source_state.py).
