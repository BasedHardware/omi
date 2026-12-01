# Keyed notes for durable listen finalization

A worker can lose a successful managed notes response or exit before saving
its notes checkpoint. The v2 gateway stores the sealed response and commits the
provider attempt and usage rollup together. A retry with the same request can
recover that response without dispatching again. A new input revision gets a
new operation key.

Admission defaults off. When enabled, the durable job stores its notes protocol
at creation. Redelivery, redrive, and a change to admission preserve the
original protocol, and the stored job creation time keeps the prompt clock
stable across retries.

The sealed response is replayable for up to 24 hours, bounded by the 30-day
claim lifetime. Account deletion fences claim and settlement and sweeps the
keyed attempt row. Physical expiry of the sealed response in the accounting row
still needs custody approval before activation.

For ordinary sync, the generation uses the original finalization job ID and
the source revision submitted to the gateway. Workerd saves that key before
submitting. An operator can hand an interrupted job back only at the parked
queue epoch and after an authenticated lookup confirms usable notes. The sync
outbox resumes under the new Python owner epoch. It applies the saved result
only to the submitted revision and uses a new key for newer content. The
normal notes write records reconciliation under the same source fence.

For rollback, turn admission off and keep v2-compatible workers, gateway, and
wipe code in service while pinned jobs drain. Quarantine any pinned jobs that
cannot drain before routing work to a pre-v2 image. Release must verify rollback
custody before activating admission.

See the [pipeline contract](../../listen_pusher_pipeline.mdx#keyed-managed-notes).
