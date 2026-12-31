# Manual merge speech checks

[Manual merge and live audio](../conversation-lifecycle.md#manual-merge-and-live-audio) keeps the
existing admission switch and default. A manual merge must preserve each complete input. A pending
cut, deleted speech, a live claim on an input or an unreadable recording prevents transfer.

Correction transfer seals the result. Recovery retracts an unsealed target and restores the
sources. After transfer, unsafe cleanup retains the remaining sources for review.

New durable merges store UTC bounds and `speech` in `external_data.merge_metadata.source_details`.
Each direct source has kind `ordinary` or `v3`. A repeated merge carries a flat list of leaves with
their original bounds and intermediate `via` IDs. The limit is 500 leaves and 500 distinct origins.

Recording claims alone cannot show ordinary words. Mixed cards now also check each ordinary
origin and its time bounds before showing text or playing copied audio. Older cards without
this evidence keep their existing read rule. The [shared cases](../../../tests/integration/shared-read-rule-cases.json)
and [loopback checks](../../../tests/integration/test_manual_merge_speech_firestore.py) cover
repeated merges, source changes and recovery.
