# Stage the Batch quarantine sweep cutover

SCA-7495 stages removal of the duplicate scheduled Python Batch quarantine
walk. The dedicated dispatcher continues the document-order walk. The inline
fallback remains when the dispatcher is disabled, and an authenticated
reconcile can still request recovery. Shared Firestore queue, projection,
record/WAL and enrichment consumers continue serving existing obligations.

Release uses the standalone Phase A change to switch the duplicate caller off
after the Go Batch coverage, recovery and custody checks. The Phase B draft
removes the temporary flag after another 24 clean hours. See the
[caller inventory and release runbook](../../runbooks/go-batch-python-sweep-retirement.md).
