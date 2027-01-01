# Paid transcription while renewal updates arrive

An expired billing period can project a renewing subscriber to Basic after
they have already used Basic’s entire monthly allowance. Under
[cloud admission](../entitlement-and-caps.md#cloud-admission), active paid
plans without scheduled cancellation keep their paid limits until 24 hours
after period end. Plus retains its finite cap.

The 24-hour clock starts only at a known end. Zero is the Unix epoch and
has expired. A missing end on a legacy, comped or incomplete paid row means
no known expiry. Access continues while the row remains active, paid and
without scheduled cancellation, even after 30 days. Billing can supply an
end or change eligibility. The period start cannot establish expiry because
an annual subscription may have started months ago.

Named and full enrollment apply to Listen, sync and batch funding. Percentage
enrollment gates phone-first sync. Go uses the funded claim. Python batch
[rechecks renewal at Basic exhaustion](2026-12-31-batch-renewal-grace.md).
The existing flag and rollout settings are unchanged.
Sync now asks older clients to retry a definitive 429 after four hours so
upgrades can take effect sooner.

[Resolver tests](../../../tests/unit/test_paid_renewal_grace.py) cover read
reuse and Plus limits. [Admission tests](../../../tests/unit/test_sync_cloud_admission.py)
exercise heavy usage, missing ends, expiry and cancellation across the paths.
