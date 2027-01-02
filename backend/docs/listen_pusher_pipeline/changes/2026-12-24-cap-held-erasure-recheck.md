# Verify held generations before closing erasure

[Cap-held cleanup](../entitlement-and-caps.md#cap-held-live-audio-and-durable-redrive)
now lists all versions of each named object again after the last deletion.
A late generation at an earlier name or an incomplete listing leaves the manifest
available for the existing retry. Verification reads names only. A longer name
sharing the prefix does not block completion.

The deletion gate and hold checks from
[the previous cleanup change](2026-12-24-cap-hold-erasure.md) run before each delete.
They run again after verification and before the manifest is retired.
A remainder defers cleanup without holding the owner's queue.

A worker can stop after removing the metadata object while the choice is still
reserved. The next run finishes a settled hold, or checks an admitted batch job,
when GCS reports that object missing. A readable object still gates recovery by
its original lane. A timeout defers cleanup. The worker still checks owner
eligibility and batch projection. It does not dispatch the hold or charge the
choice again. `backend/tests/unit/test_processing_backlog_worker_review.py`
covers the stopped worker, the deferred cleanup and the following item.

This adds one version listing per distinct name, including any pagination.
The check is always active for GCS and leaves the deletion targets unchanged.
It cannot prevent writes after the final observation of each name.
The synthetic cases in `backend/tests/unit/test_held_content_deletion.py`
cover late noncurrent versions, listing failures, neighbouring names and retry
for both legacy deletion and the v4 terminal receipt.
