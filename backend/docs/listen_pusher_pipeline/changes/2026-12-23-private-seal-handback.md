# Fence a private receipt transfer without settling held chunks

For #29267 the [one-owner procedure](../../../scripts/go_handback_job.md)
combines the existing Firestore receipt writer with a dedicated SQL seal.
Only the selected owner's watermark may change in SQL. Workerd writer locks
cover one bounded Firestore operation at a time. No ordinary seal, audio read,
tenant creation, chunk settlement or entitlement change is part of this path.

An interrupted dedicated lease keeps ordinary Python and Go writers out,
even before page one. A fresh audited recovery must reconcile the original
metadata and full receipt history after expiry. No dispatcher, grant, service
route or ramp change is installed. The regular lease policy remains unchanged.
