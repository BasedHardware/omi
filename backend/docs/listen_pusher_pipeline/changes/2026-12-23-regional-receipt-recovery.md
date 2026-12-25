# Regional audio without a receipt is recovered

If a writer stopped after storing a regional pack and before publishing its receipt, no reader
could find the audio and nothing retried. Python, `pushd` and the Go listen batch writer now set
`pending_for` on a new regional route and remove it on publication. Readers ignore the field.

Strict raw inventories publish such packs after verifying the stored media and manifest, through
the existing fenced transaction (`utils/other/raw_live_recovery.py`). A recording without a pending
route runs the same number of queries as before and no extra listing. Ordinary playback listings
do not publish.

`RAW_LIVE_RECEIPT_RECOVERY_ENABLED=false` stops the recovery and keeps the field. Counters, limits and
queries: [runbook](../../runbooks/audio-durable-outbox.md#regional-packs-without-a-receipt-sca-10567).
