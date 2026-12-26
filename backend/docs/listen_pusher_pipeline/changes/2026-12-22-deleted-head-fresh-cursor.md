# Keep fresh priority after a deleted head and a long backlog

The [deleted-head retry](2026-12-22-deleted-merge-head.md) could stall on a
full 32-row page of backlog. Python ordered merge now asks for one pending
fresh row strictly after the first live backlog candidate, ordered by capture
time and segment ID. The query runs in the retry transaction using the existing
fresh index. An unready fresh row still blocks progress. With no fresh row,
the backlog candidate proceeds through the usual release and depth checks.

The eight-row deletion limit, privacy checks, purge ownership and flags are
unchanged. Roll back the worker image to restore the page scan. Regression
coverage lives in `test_batch_pipeline_merge_deleted_head.py` and
`test_store_conformance.py`.
