# Paid transcription while renewal updates arrive

An expired billing period can project a renewing subscriber to Basic after
they have already used Basic’s entire monthly allowance. Under
[cloud admission](../entitlement-and-caps.md#cloud-admission), active paid
plans without scheduled cancellation keep their paid limits until 24 hours
after period end. A missing end remains eligible until billing supplies an
end or changes the subscription. Plus retains its finite cap.

Named and full enrollment apply to Listen, sync and batch funding. Percentage
enrollment applies to phone-first sync, which passes the renewal decision
directly to batch. The existing flag and rollout settings are unchanged.
Sync now asks older clients to retry a definitive 429 after four hours so
upgrades can take effect sooner.

[Resolver tests](../../../tests/unit/test_paid_renewal_grace.py) cover read
reuse and Plus limits. [Admission tests](../../../tests/unit/test_sync_cloud_admission.py)
exercise heavy usage, missing ends, expiry and cancellation across the paths.
