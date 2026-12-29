The [large conversation page contract](../conversation-lifecycle.md#resuming-large-conversation-pages)
lets Siri continue through long hidden runs and verified prefixes without treating a short page
as authority to remove unseen entries. Existing clients can fill past the first hidden window.
An inconclusive marker result still fails closed. No feature flag or storage change is needed.

The route cases in `backend/tests/unit/test_home_hidden_run_pagination.py` exercise offsets,
cursors and deletion checks. `app/test/providers/siri_authoritative_fetch_test.dart` covers
same-position retries and index preservation. Reverting the change restores the prior behavior.
