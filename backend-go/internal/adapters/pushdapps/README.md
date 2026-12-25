# `pushdapps`: Python-owned realtime app integrations and audio-bytes apps

This adapter forwards one transcript dispatch to backend-sync's private
`/internal/pushd/realtime-integrations` route. Python owns the app catalogue,
webhook call, proactive notification processor and user-visible sinks. The Go
adapter does not call app webhooks directly and does not retry or fall back when
the HTTP outcome is unknown.

| Rule | Test |
| --- | --- |
| The endpoint is HTTPS, has the exact private route, and carries no URL credentials, query or fragment. | `TestNewRejectsNonHTTPSOrWrongRouteBeforeCredentials` |
| A transcript request carries the authenticated caller token, bounded request metadata and a JSON segment list. The pushd session supplies a stable request ID made from its binary-generated session ID and per-session sequence. | `TestTranscriptForwardsJSONWithDedicatedBearerAndAcceptsDuplicate`, `TestTranscriptEncodesMissingSegmentsAsAnEmptyList` |
| Only `202 accepted` and `202 duplicate` are successful receipts. An unknown or non-accepted outcome is reported after one attempt, without fallback or retry. | `TestTranscriptUnknownOutcomeIsNotRetried` |

`Audio` forwards one batched audio-bytes app item to the sibling
`/internal/pushd/realtime-audio-bytes` route, where Python runs
`trigger_realtime_audio_bytes`. It uses the same OIDC audience and caller.

| Rule | Test |
| --- | --- |
| The body is the raw PCM as `application/octet-stream`; the owner and sample rate travel in `X-Pushd-Uid` and `X-Pushd-Sample-Rate`, never in the URL. | `TestAudioPostsRawPCMWithOwnerAndRateHeadersAndAccepts202` |
| Only `202 accepted` succeeds. Any other status is an error after exactly one request: audio-bytes apps are best effort, as in Python's pusher. | `TestAudioNon202IsAnErrorAfterExactlyOneRequest` |
| An empty batch, one over the route's 4 MiB + 4 KiB body limit, a missing owner or an out-of-range sample rate is refused before sending. | `TestAudioRefusesInvalidBatchesBeforeSending` |
| The audio endpoint is the realtime-integrations URL's sibling route; any other URL is refused. | `TestAudioURLIsTheSiblingRouteAndNewAudioRejectsAnyOther` |
