# Phone calls resolve the caller’s plan

Status: resolved.

apid and parityd use `entitlementstore.Plans`. The caller's plan is read
through the Firestore fence, with no provisioning. The phone-call unit keeps
the monthly counter and config overlay. See the
[entitlements wiring answer](entitlements-phonecalls-entitlements-wiring.md).
