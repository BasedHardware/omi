# Keep the last words and the right overview at End

The [End cut](../conversation-lifecycle.md#conversation-ownership-after-end) takes effect immediately
even when its timestamp exactly matches the recording's Finish. Without an owner cut the existing
transcript wait still applies.

With the outline tail guard on, finishing a stretch rechecks an exact cache hit that an earlier
open pass copied from a shorter transcript. The paid line count distinguishes this case from an
unchanged outline. If the refresh fails, the builder keeps the prior outline and its preview.
The existing per-fingerprint attempt limits still apply.
When a published card splits a joined window, each fragment takes its overview and participants
from topics that start on its own lines, even if their titles repeat.

The existing switches and defaults are unchanged. Synthetic cases live in
`test_reliability_experiment_end_open_conversation.py`, `test_conversations_v3_outline_compact_reuse.py`
and `test_conversations_v3_tail_bleed.py` under `backend/tests/unit/`.
