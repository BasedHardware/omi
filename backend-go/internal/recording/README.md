# Recording projection

Only workerd folds durable facts. No deadline changes a state or a Home response.
The shadow switch is GO_RECORDING_SHADOW. Install session migration 028 manually
and configure the recording_facts expiry policy before enabling producers.
Disable producers first on rollback, then stop the drain. Leave purges enabled.

| Rule | Test |
| --- | --- |
| Every pair of states, deadline, replay and Home projection | `TestEveryCheckpoint` and `FuzzReplay` |
| A delivery needs a live tenant and an immutable fact | `TestInvalidDelivery` |
| Receipt and projection commit once and cascade with the tenant | `TestRecordingConcurrentDeliveryAndCascade` |
