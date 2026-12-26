# Explain incomplete account exports

The [recording disclosure rules](../conversations-v3.md#day-pagination-and-reconcile-reads) still decide which words may leave the account. An explanation never grants access to a row. Reason counts carry no identifiers, quotes or exception text.

- A confirmed deletion or recording restriction can leave a conversation out of a complete file. The file counts these exclusions in `export_omissions`.
- A missing or invalid source, uncertain link or unknown interval keeps the safe parts of the file available. Each affected conversation contributes once to `export_issues`. The final `export_complete` is false.
- A temporary visibility failure gets one retry. A buffered request that still fails returns HTTP 503 with `Retry-After`. An active stream ends at a record boundary with `export_error` set to `temporary_read_failure`, `retry_after_seconds` and `export_complete` set to false. Discard that file. A disconnected or truncated response also fails.

Complete streams retain the exact completion suffix. Successful buffered exports may still omit that field. The private archive job continues to require a complete result before publication. No backfill, rollout flag or change to stored recordings is required.

Synthetic tests in `test_data_export_strict_reads.py` and `test_pre_pairing_quarantine_export.py` exercise the HTTP and private archive paths.
