# Measuring batch silence and Listen failures

Each settled paid vendor attempt with complete inspection evidence contributes to three
counters by provider and admitted language bucket. Compare increases over the same 48–72
hours. Divide `omi_batch_pipeline_vendor_vad_speech_seconds_total` by
`omi_batch_pipeline_vendor_vad_audio_seconds_total` for strict speech share. Substitute
`omi_batch_pipeline_vendor_vad_candidate_retained_seconds_total` for the numerator to
estimate the share sent after keeping 250 ms around each speech span, joining overlaps
and clipping to the unit. No audio or timestamps change. A missing measurement contributes
to none of the three counters. Abandoned attempts follow the existing conservative billing
assumption. Old workers ignore the additive, numeric-only `provider_intent.attempt_vad` field.

The existing attempt-audio breakdown reports zh, ja, ko, hi, ar and he separately.
During rollout, include the old `eval_unsupported` series when summing those six.
The [routing runbook](../../runbooks/batch-vendor-routing-capacity.md) describes the
agent warning and human page. Routing and caps stay unchanged.

For an unexpected Listen receive exception, `omi_listen_receive_failures_total`
records the operation, exception category, platform, source, whether first audio arrived
and provider. Compare its increase with server 1011 closes. Normal disconnects and handled
storage refusals bypass the counter. The counter observes the failure before teardown,
so a failed close can leave an exception without a corresponding server close.

The [no-frames timer](../live-listen.md#soniox-idle-transport) defaults to 10 seconds.
Set `SONIOX_IDLE_NO_FRAMES_SECONDS=20` to restore the previous interval. Monitor idle
reopens, failures, refusals and connected time per demand hour alongside first-text latency.
