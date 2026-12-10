# Speech-positive empty sync completions

Completed phone upload receipts can carry `result.speech_detected_no_text`. Batch projection sets
it when a unit settles as `no_recoverable_speech` with at least two seconds of measured speech.
Legacy sync uses the speech-positive empty-success guard reasons. The verdict is optional and
ships in the existing completion write. Both status polling and receipt wait can deliver it.
The backend reports fresh completions carrying the verdict by protocol and lane in
`omi_sync_speech_detected_no_text_completions_total`.
