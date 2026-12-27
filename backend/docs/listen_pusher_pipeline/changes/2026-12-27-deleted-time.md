# Hold recordings uploaded after a deletion request

A device may send an older recording after the owner asked to erase that period. The
[deleted time contract](../sync-and-recovery.md#deleted-time) checks the recording date at upload, before
transcription and before publication. Support can review held items without seeing their content. An
exception for an undated recording covers one item. Repeating an age refusal grants no exception.

`DELETED_TIME_ENABLED` defaults to `off`. The separate 30-minute fallback stays disabled pending explicit
approval. Even with checks enabled, failed list and account reads make uploads retry. The
[runbook](../../runbooks/support-operator-cli.md#deleted-time) requires the client fix on every phone,
working alerts and a full hour without a stale-list alarm after setting a cutoff.

[Python tests](../../../tests/unit/test_deleted_time.py) cover the default response and the optional time
limit. [Worker tests](../../../../backend-go/cmd/workerd/session_deleted_time_copies_test.go) check renewal,
storage age and erasure while a review is pending.
