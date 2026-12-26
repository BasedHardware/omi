# Exact-membership record repair hold

The record-seal repair, no-job backfill, partial-finish and partial-continuation
writers can now refuse a conversation only when its full path appears in a
revision-pinned secret manifest. Checks run at commit boundaries, including
partial continuation admission, so a plan made before the hold cannot commit a
seal or reactivation afterward.

The manifest is an operator-supplied Secret value. No recording paths or hold
markers are stored in source, logs or conversation documents. A missing or
stale manifest fails closed when the hold is enabled. The chart default stays
off; this change does not activate a production hold. The phone late-upload
acceptance route remains available, and the hold has no automatic expiry.

Activation requires the authorized operator's exact membership, independent
custody review, and confirmation that guard-aware repair writers are serving
with no older in-flight repair process. Release only the recordings cleared for each pilot stage
under the record-seal contract.

See the [record-seal contract](../record-seal-and-scheduling.md#exact-membership-repair-hold).
