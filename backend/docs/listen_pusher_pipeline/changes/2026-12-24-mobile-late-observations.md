# Delayed phone upload observations

[MOBILE_LATE_UPLOAD_ENABLED](../../feature-flag-registry.md) defaults off. Only `true` reports
`omi_batch_pipeline_mobile_late_events_total`. Off and drain skip observations, including in-flight pages.

- `empty_marked` and `coordinator_registered` count committed changes. Registration can finish without speech work.
- `first_page_text` and `later_page_text` require a completed page receipt naming the updated conversation
  and projected content at coordinator advance. Later pages can repeat within a session. These are page counts.
- `source_also_billed_risk` flags positive allowance receipts for the original upload and initial page.
  Overlap needs separate verification. Missing evidence is inconclusive. `page_usage_excess` compares
  seconds within a single receipt. Neither count establishes duplicate charges or their absence.

[Tests](../../../tests/unit/test_mobile_late_metrics.py) cover receipt binding, silence, transaction timing and read failures.
