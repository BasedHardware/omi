# `pushdapps`: Python-owned realtime app integrations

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
