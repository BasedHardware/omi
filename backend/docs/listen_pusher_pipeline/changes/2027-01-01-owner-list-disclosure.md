# Source checks on owner lists

Action item lists, scoped task IDs, daily recaps and memory pages share the request deadline with linked transcript reads. A source batch contains at most 50 conversation documents and can retry once within the same budget. Only a complete reply can establish that a legacy document is absent. An incomplete verification still fails closed.

Batch speech classification scans the transcript once for batch scopes and at most once for the recording type. Copy matching skips an entire deletion group only when its lines are beyond the combined clock correction and phrase matching windows. The original line order and matching rules apply to every group within reach.

The change ships with the backend. Revert the patch to restore the prior read strategy. There is no flag, index or stored data change.

The HTTP tests in `tests/unit/test_owner_list_sources.py` exercise slow and incomplete reads. The loopback test in `tests/integration/test_reader_source_state.py` checks recording claims and withdrawals across source batches.
