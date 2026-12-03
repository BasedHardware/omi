# Retire the prerecorded language gate percentage

`STT_PRERECORDED_LANGUAGE_GATE_PERCENT` (default 0) let a stable uid cohort on legacy sync and batch intake, or
an audio-hash cohort elsewhere, take its route from the self-hosted language gate instead of the Modulate LID
probe. It was never set in any environment. Production also leaves `HOSTED_LID_API_URL` empty with the GPU fleet
off, so the gate has no endpoint to call.

Removed: `language_gate_percent`, `language_gate.enforced_for`, `record_enforced` and
`omi_stt_language_gate_enforced_total`, the enforced branch of `batch_language.resolve_language`, and the
`cohort_key` argument that only the cohort read (sync segments, batch intake, shadow intake), plus the `uid`
argument of intake's `_classify_unit`, which only passed it on.

Kept, because other paths reach them: `self_detect`, the shadow comparison and its metrics, the confident skip on
legacy sync (`STT_PRERECORDED_LANGUAGE_GATE_CONFIDENT_SKIP`), the vendor-outage self-LID fallback
(`BATCH_VENDOR_FAILOVER_ENABLED`), `self_language_class` continuity checks, the batch-shadow qualification pair,
and the worker's acceptance of `self_lid` evidence. The declared-unsupported route
(`declared_unsupported_language_route`) and routing by detected language are untouched. `resolve_language` returns
the same decision it returned with the percentage at 0. Contract: the language routing section of the
[pipeline contract](../../listen_pusher_pipeline.mdx).
