# SCA-9360 · Deliberate Finish

[Recording-derived conversations](../conversations-v3.md). Enable Parakeet v2 priority,
the private apid listener and intake together, then the publisher and subscriber before releasing
the Flutter build. For rollback stop new client exposure, disable SSE, set
`OMI_PRIORITY_FINISH_ENABLED=false` on intake and finalizers, then drain admitted leases and
paid intents before removing the listener. Ordinary Home reads
survive disabling SSE. No changes to ambient scheduling or silence uploads.

## Delivery details

`OMI_PRIORITY_FINISH_ENABLED` defaults on (R-20261215-01). Supported languages bypass the
legacy async Soniox rollout even without a socket. An absent or unavailable dispatcher leaves
the work on the durable GPU path. Only explicit rollback restores the former routing policy.

`OMI_FINISH_SOCKET` defaults empty. On finalizers and record drain workers it selects the local
`apid --finish-socket PATH` dispatcher in a private 0700 directory shared only with intake.
Set `HOSTED_PARAKEET_API_URL` on apid to the L4 service root. The dispatcher accepts up to four
concurrent authorized mono WAV units of at most 300 s and posts multipart audio to
`/v2/transcribe` with `X-Omi-STT-Surface: finish`. The GPU live queue deadline applies.
Use a fresh socket directory on each start. There is no ingress route to the socket.

The finalized explicit stop and the closed upload must agree. Regular intake stages retained
references, pins all siblings and admits the record atomically. A direct GPU attempt claims a
ready first attempt with that seal, holds the standard compute grant and rechecks privacy before
IO. Only declared unsupported languages with a Soniox hint use synchronous Soniox. The same paid
intent has a delayed recovery delivery. An unproved language, lost lease, denial, silence ambiguity
or failed dispatch leaves canonical recovery in charge. Only ordered merge and whole-record proof
release the builder. The client never owns transcription, lease renewal or note persistence.

`OMI_FINISH_STREAM=1` (default off) on API and notes workers enables read-only Finish subscriptions.
The matching Flutter build uses `--dart-define=OMI_FINISH_STREAM=true`. Alongside the existing tap
header, End sends `X-Omi-Finish-Source` (app, phone or pendant). The client seals local audio at
the packet boundary without sending an End checkpoint. It follows the accepted ID on authenticated
`GET /v1/conversations/{id}/summary/stream` with `X-Omi-Finish-Stream: 1` and the same tap.
The normal background lease streams the existing notes prompt. A `section:` frame contains JSON
with the derived ID and provisional markdown. The first section triggers one detail read for the
writing row. The shipped `LiveSummarySection` joins the same in-memory stream through its existing
opener. The client never persists previews. The base64 JSON `done:` frame adds
`conversation_id` and `route` to committed structured notes and coverage. Re-read that row once.
Encrypted pub/sub has a 120 s locator for late subscribers and no durable preview text.
Recording subscriptions follow the native binding when present. Legacy manual rows require current
membership in `v3_recording_ids`. Failed or declined passes signal an error. Each five-second
heartbeat rechecks the row for a missed completion or failure without replaying sections. On error or
disconnect ordinary Home sync recovers the result. Released clients retain their original protocol.

First composited Home notes produce a timing-only POST to `/v1/telemetry/home-rows` with
`finish_tap_ms`, `elapsed_ms` and `route`. Owner-scoped tap and stage keys expire after one hour.

## Readback

Use one complete post-rollout 24 h window in ro-prod GMP and compare with the preceding matched
window. Check scrape coverage and require nonzero volume. Group the two histograms by route and
source. Repeat the quantile with 0.95 and the strict bucket with 9.999. The denominator includes
every received opted-in tap, even if upload failed, no speech landed, Redis failed, or the app closed.
Sum all routes before dividing by source. A missing numerator with positive taps means zero successes.
Retain unknown attribution. A phone that never sends End is outside server coverage.

```promql
histogram_quantile(0.50, sum by (le,route,source) (increase(omi_conversations_v3_finish_home_visible_seconds_bucket[24h])))
histogram_quantile(0.95, sum by (le,route,source) (increase(omi_conversations_v3_finish_first_token_seconds_bucket[24h])))
sum by (source) (increase(omi_conversations_v3_finish_home_visible_seconds_bucket{le="4.999"}[24h])) / sum by (source) (increase(omi_conversations_v3_finish_stream_taps_total[24h]))
sum by (source) (increase(omi_conversations_v3_finish_first_token_seconds_bucket{le="2.499"}[24h])) / sum by (source) (increase(omi_conversations_v3_finish_stream_taps_total[24h]))
sum by (source) (increase(omi_conversations_v3_finish_stream_taps_total[24h])) - (sum by (source) (increase(omi_conversations_v3_finish_home_visible_seconds_count[24h])) or (0 * sum by (source) (increase(omi_conversations_v3_finish_stream_taps_total[24h]))))
histogram_quantile(0.95, sum by (le) (increase(omi_conversations_v3_end_tap_to_summary_seconds_bucket[24h])))
sum by (outcome) (increase(omi_native_finish_transcript_settlements_total[24h]))
sum by (route,outcome) (increase(omi_batch_pipeline_direct_finish_units_total[24h]))
```

The last tap-to-summary histogram is storage time. Keep the existing request-to-visible and
native ledger clocks as independent cross-checks. TTFT uses the first model callback timestamp,
so clock skew, cache hits and missing stream events must be reported with coverage. Home counts
committed notes in a visible frame. Preview text and offscreen layout do not qualify.

## Stop conditions

Compare five-minute rates by job to pre-release rates throughout the window. Inspect the corresponding
request logs and recovery receipts for every spike. Fail for custody regression, unrecovered 5xx,
a lost-unit arm over 0.2%, or a trip of the existing batch quality gate. Empty series cannot certify safety.

```promql
sum by (job,stage,reason) (increase(omi_audio_custody_failures_total{namespace="prod-omi-backend"}[5m]))
sum by (job,stage) (increase(omi_audio_custody_would_drop_total{namespace="prod-omi-backend"}[5m]))
sum by (job) (increase(omi_audio_custody_commits_total{namespace="prod-omi-backend"}[5m]))
sum(increase(omi_pusher_http_requests_total{job="prod-omi-pusher",status_class="5xx"}[5m])) / sum(increase(omi_pusher_http_requests_total{job="prod-omi-pusher"}[5m]))
sum by (outcome) (increase(omi_conversations_v3_finish_stream_events_total[5m]))
```

For the API use Cloud Logging `httpRequest.status>=500 AND (httpRequest.requestUrl:"/v1/conversations" OR httpRequest.requestUrl:"/v1/telemetry/home-rows")`.
Check the operator's serving census per arm, including delayed vendor recovery, with the following
aggregate query over the quality sample. Also require T1, T2 and T4 CLEAN from
`backend/scripts/rollout/batch_quality_gate.py`. Unknown or missing evidence stays unverified.

```jq
[.terminal_unrecovered_vad_speech_seconds, .terminal_unrecovered_speech_denominator_seconds, .measured_held_vad_speech_seconds] as $v |
{custody: .custody, speech_trip: (
 if ($v | all(type=="number")) and ($v[1]+$v[2] >= 3600)
 then (($v[0]+$v[2])/($v[1]+$v[2]) > 0.002) else null end)}

```

Separately group settled ledger units by rollout arm. Divide unique unrecovered units by unique admitted units in the same cohort. Keep pending units separate and reject incomplete cohorts. T2 independently evaluates unrecovered VAD seconds plus measured held speech divided by speech
denominator plus measured held speech at 3,600 s or more. Any measured unit of at least 120 s also trips.
