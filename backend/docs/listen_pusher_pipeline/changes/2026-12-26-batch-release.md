# Batch retry ownership

Only the claimant can defer a recording. Failed flights released by the Python pump now follow the existing CAPTURE_RETRY_CAP_ENFORCED setting, just like expired leases. Shutdown deferrals still refund the attempt. Monitor quarantine and vendor spend during rollout.

Covered by [claim retry](../../../tests/unit/test_batch_record_claim_retry.py) and [release cap](../../../tests/unit/test_batch_release_cap.py).
