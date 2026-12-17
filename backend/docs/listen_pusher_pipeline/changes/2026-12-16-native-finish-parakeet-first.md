# Native Finish keeps Parakeet languages on the GPU lane

An explicit, complete native Finish used to send every Soniox-accepted language to canonical Soniox jobs in
five-minute units (`native_finish_route`, `CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT`), about 66 h/day of
paid Batch Soniox while the L4 Parakeet capacity sat idle. Now a Finish whose recorded language is Parakeet-capable
or auto (anything outside `config.server_batch.UNSUPPORTED`) takes the same GPU record lane as an automatic capture.
Unsupported languages that Soniox accepts keep the Soniox Finish route. Partial and automatic captures are unchanged.

Kill switch `BATCH_NATIVE_FINISH_PARAKEET_FIRST_ENABLED` (default on, read through `config.policy.kill_switch`);
`false` restores Soniox Finish for every Soniox-accepted language. It applies to new admissions only (SCA-3664).

Contract: [durable record admission](../record-admission.md#durable-live-and-desktop-record-admission-dark).

[Tests](../../../tests/unit/test_native_finish_provider_route.py)
