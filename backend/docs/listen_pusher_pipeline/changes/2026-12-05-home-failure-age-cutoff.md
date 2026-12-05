# Age out old failures on Home and Activity reads

Activity's failure list kept "Processing Failed" rows for conversations captured weeks or months ago.
Nothing aged them out, and they could not be dismissed. The
[Home failure age cutoff](../../listen_pusher_pipeline.mdx#home-failure-age-cutoff) stops presenting a
failure as one once its capture ended more than seven days ago. This is a read-time projection only:
audio, transcripts, conversation rows and attention items are not written, and the storage-facing
`home_step.classify` (used by the census, health review and the home feed) is unchanged.

## Client mapping

Released clients decide "failed" in `app/lib/pages/conversations/home_rows.dart` `isFailedConversation`.
A v3 `tile_state` wins when present; otherwise `status == failed` or `home_step == failed` decides. The
projection therefore rewrites every one of those signals, using only values released builds already parse:

| Aged failure | `home_step` | `status` (wire) | `tile_state` (wire) | Client result |
| --- | --- | --- | --- | --- |
| Has a real title, overview, user title or transcript | `ready` | `failed`, `processing` or `merging` becomes `completed` | `failed` becomes `done` | Normal finished row |
| Empty | `noise` | `failed`, `processing` or `merging` becomes `completed` | `failed` becomes `done`, plus `home_hidden=true` | Hidden, as other empty captures are |

Every aged wire copy also carries `summary_retryable=false`, because mobile list rows draw "Summary failed"
with Retry from that field alone. A stranded `processing`/`merging` status is rewritten too: web polls and
macOS shows a processing chip for any `status=processing` row that is not `home_step=failed`.

## Anchor

No stored field records when a conversation failed. Conversation rows use the existing Home age anchor,
`finished_at` and then `created_at`. Attention items use their own `created_at` (the failure moment), or the
retry claim's later `completed_at`/`created_at`, so a recent retry that failed still shows.

## Limits

- Conversation detail (`GET /v1/conversations/{id}`) still returns the stored state, so the detail page
  keeps Retry. Reprocess reads storage and is unaffected. As the 2026-11-07 note records, the app can
  replace a list row with a detail result after the user opens it.
- Search and browse reads do not apply Home projection. The default list never returns stored
  `status=failed` rows.
- Retry-all acts only on visible items, so aged ones are never reprocessed unseen. Seen-all still marks
  every active item.
- A bounded attention read (`limit`) counts hidden aged items toward the limit, so it reads no more
  candidates than before.

## Rollback and readback

Set `HOME_FAILURE_AGE_CUTOFF_ENABLED=false` to restore current behavior; no data needs repair.
`omi_home_processing_age_total{reason="aged_out"}` counts aged presentations, not unique rows.
