# Speech-positive empty sync completions

Completed phone upload receipts can carry `result.speech_detected_no_text`. Batch projection sets
it when a unit settles as `no_recoverable_speech` with at least two seconds of measured speech.
The two-second floor is fixed phone retention policy and is independent of the vendor recovery
setting `BATCH_VENDOR_MIN_SPEECH_SECONDS`. Production routes new uploads through batch and fences
legacy admission in dark mode. The optional verdict ships in the existing completion write.
Both status polling and receipt wait can deliver it.
The phone keeps flagged copies for 60 days after confirmation under either age policy and gives
them lower eviction priority under storage pressure.
The backend reports fresh completions carrying the verdict by protocol and lane in
`omi_sync_speech_detected_no_text_completions_total`.
