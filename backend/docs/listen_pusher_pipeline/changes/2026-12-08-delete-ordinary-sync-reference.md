# Ordinary-sync reference receiver removed

The private `POST /internal/finalization/sync-reference` receiver, its replay
harness, and the `go_finalization_cohort.py` membership CLI are deleted.
Listen finalization replay (`claim_finalization_replay` and the quiet
emulator proof) is unchanged. Go batch and the shared workerd erase barrier
are unchanged.

No flag, env default, or wire contract in `listen_pusher_pipeline.mdx` changes.
`WORKER_SYNC_FINALIZATION_REFERENCE_*` was read only by the deleted receiver.
