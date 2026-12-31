The existing Listen teardown loss log includes [bounded gap evidence](../observability.md#unsaved-transcript-gaps)
so a later investigation can distinguish separate unsaved intervals. No new
reads, destinations, flags or rollout. Synthetic regression coverage lives in
`tests/unit/test_listen_teardown_gaps.py`. Revert this change to restore count-only logging.
