# Correlate rejected sync uploads with Cloud Run request traces

The two sync upload POST routes now emit one final decision for each HTTP
400–599 returned or raised inside the multipart route. Filter stdout on
`jsonPayload.event="sync_upload_decision"` (route `sync` or `receipt`) or
`jsonPayload.event="capture_receipt_upload_503"` (receipt 503 only, existing
fixed route and memo). The separate designed-refusal sample can describe an
intermediate answer. Do not count it as a final decision.

Join the Cloud Run request log on `trace` and check the route, status and time.
The application uses the validated W3C or Cloud trace and the configured
Google Cloud project. Missing or invalid context leaves the decision unjoined.
Unmarked receipt 503s keep the legacy `unknown` reason and may include a typed
`body_code`. Unlisted reason and branch values become `unknown`. No user,
session or recording identifiers, request text, header values or audio appear.

A session mismatch may carry the final [rollover outcome](2026-12-22-rollover-outcomes.md),
including the `s1_` prefix. A replacement answer discards the earlier marker.
There is no decision for successes, prechecks, exceptions without HTTP status,
platform errors or responses constructed outside the route.

The production `_Default` sink checked on Dec 22 excludes entries with
`jsonPayload.event:*` from its `app-stdout-info-sample90` sampling rule.
Confirm that exemption and structured JSON parsing before using these events
to reconcile refusals. Some request logs, including 429s, are sampled separately.
A caller can reuse a trace ID, so treat multiple matches as ambiguous.
Framework validation 422s, account-erasure 410s and unhandled errors generated
outside this wrapper can have no corresponding decision.

[Synthetic tests](../../../tests/unit/test_sync_upload_decision.py) bound each
stdout line to 512 bytes including its newline. At 2.25 million sync 503s per
day (Dec 9), those lines alone would add at most 1.152 GB/day before Cloud
Logging metadata. Other refusals add up to 512 bytes each. No additional
storage reads or metric series. Switching `SYNC_UPLOAD_RESPONSE_ATTRIBUTION_ENABLED`
off stops the new records and the existing response/read counters. The legacy
receipt 503 record remains active.
