# Full cloud admission rollout

Release can ramp [full admission](../entitlement-and-caps.md#cloud-admission)
without changing the phone-first canary. Clear the payload to roll back the
full percentage while keeping named users. No rule changes on deploy.
See the [cohort tests](../../../tests/unit/test_cloud_admission_rollout.py).
