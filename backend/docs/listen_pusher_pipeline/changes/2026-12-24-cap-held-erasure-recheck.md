# Verify held generations before closing erasure

[Cap-held cleanup](../entitlement-and-caps.md#cap-held-live-audio-and-durable-redrive)
now lists all versions of each named object again after the last deletion.
A late generation at an earlier name or an incomplete listing leaves the manifest
available for the existing retry. Verification reads names only. A longer name
sharing the prefix does not block completion.

A reserved retry can finish a settled hold or check an admitted batch job
when GCS reports the metadata object missing. A readable object still gates
recovery by its original lane. A timeout defers cleanup. The worker still
checks owner eligibility and batch projection. It does not dispatch the hold
or charge the choice again.
The queue regression in `backend/tests/unit/test_processing_backlog_worker_review.py`
checks both paths and the following item.

This adds one version listing per distinct name, including any pagination.
The check is always active for GCS and leaves the deletion targets unchanged.
It cannot prevent writes after the final observation of each name.
The synthetic cases in `backend/tests/unit/test_held_content_deletion.py`
cover late noncurrent versions, listing failures, neighbouring names and retry
for both legacy deletion and the v4 terminal receipt.
