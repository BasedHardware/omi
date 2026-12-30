# Recording projection

Only workerd folds durable facts. No deadline changes a state or a Home response.
Deployments pin GO_RECORDING_SHADOW=false. Install session migration 028 manually,
configure the seven-day recording_facts expiry policy and start the workerd reader
before enabling producers. This image reads and erases held audio but creates no copies.
Disable producers first on rollback, then stop the drain. Leave purges enabled.

| Rule | Test |
| --- | --- |
| Every pair of states, deadline, replay and Home projection | `TestEveryCheckpoint` |
| Any delivery order gives the same projection | `TestDeliveryOrder`, `TestDeliveryOrderSeeded` and `FuzzDeliveryOrder` |
| A delivery needs a live tenant and an immutable fact | `TestInvalidDelivery` |
| Receipt and projection commit once and cascade with the tenant | `TestRecordingConcurrentDeliveryAndCascade` |
