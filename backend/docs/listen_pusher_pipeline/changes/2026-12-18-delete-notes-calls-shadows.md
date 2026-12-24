# Retire the notes packet and calls recap shadows

[The binding PR](https://github.com/BasedHardware/omi/pull/26580) set both modes to off.
[The deletion PR](https://github.com/BasedHardware/omi/pull/26588) keeps that behavior
for [Wave 2 consumers](../refactor-integration-history.md#wave-2-evidence-and-consumers).
Finalization skips the discarded packet comparison and call projection. Notes keep
their legacy cache identity. Recaps retain the scheduler’s paging and resume loop,
delivery hour, since-last window and account deletion guard.

Remove both mode bindings from Cloud Run and the Listen and Pusher charts, retire
their cohort controls, and remove the notifications job operation dedicated to
changing these two keys. No cohort was serving. Check the prompt digest, daily
summary paging and recap window tests before release.

To roll back, revert the deletion and redeploy the preceding code and configuration
together with both modes explicitly off. Changing an environment value alone cannot
restore deleted readers.
