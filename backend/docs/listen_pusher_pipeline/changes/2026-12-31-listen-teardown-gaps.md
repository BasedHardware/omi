The Listen teardown loss log counts [unknown gaps](../observability.md#unsaved-transcript-gaps).
Recording references and intervals stay suppressed because connection-time
consent can become stale. No new
reads, destinations, flags or rollout. Synthetic regression coverage lives in
`tests/unit/test_listen_teardown_gaps.py`. Revert this change to restore count-only logging.
