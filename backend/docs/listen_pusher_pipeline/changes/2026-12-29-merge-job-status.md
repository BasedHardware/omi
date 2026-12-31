Manual merge callers can [poll the durable job](../conversation-lifecycle.md#manual-merge-completion-observation)
instead of inferring completion from a missing source or a visible target. The additive API ships without a flag.
Worker behavior and history retention are unchanged. The HTTP tests in
`tests/unit/test_conversations_merge_duplicate_guard.py` cover admission, each outcome and owner isolation.
