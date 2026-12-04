# Explicit-template reprocess reports typed failures

## What changed

When `POST /v1/conversations/{id}/reprocess` receives an explicit `app_id`,
it preserves the selected app's failure cause and returns the corresponding
status and detail. A failed selection leaves the request failed and keeps the
previous summary in place.

- **429** with `byok_quota`, `byok_rate_limit`, or `byok_invalid_key` reports
  provider-account state. Flutter shows provider-account guidance separately
  from the conversation's hourly reprocess limit.
- **502** with `app_result_failed` includes `detail.failure_class`.
  `empty_context` means there was no transcript or photo context and the model
  was never called. `empty_model_output` means the call returned no usable
  summary. One bounded warning includes the route, class and conversation ID
  for request-log correlation. Flutter keeps the existing manual retry action.
- **503** with `conversation_processing_retryable` and `Retry-After` covers
  transient provider or transport failures. Flutter can repeat the same request
  once after that delay. Unexpected Omi-side failures still return the generic
  500.

The existing per-user limit is 10 reprocess requests per hour. A typed retryable
503 releases only the slot reserved for that failed request, in its original
Redis window. A successful retry retains its own slot and records selected-app
usage once, so a 503 followed by success uses one hourly slot and records one
successful app use. Provider billing policy stays as before.

## Why

An empty summary and a provider exception both used to reach the generic 500
path with the cause lost. SCA-4388 traced 11 explicit-template requests that
all returned 500. Preserving the cause gives the client the appropriate retry
or account guidance and lets operators distinguish the two empty results.

## Rollout and flag state

The behavior ships with [omi#26301](https://github.com/BasedHardware/omi/pull/26301).
The existing `CONVERSATION_PROCESSING_RETRYABLE_PROVIDER_FAILURE_ENABLED`
switch defaults to on. Off restores the generic 500 for transient provider
failures, so those responses no longer trigger the typed-503 client retry or
the hourly-slot refund. The typed BYOK 429 and empty-result 502 still apply.
Reverting the implementation restores the previous explicit-template behavior
without a migration. See the [conversation lifecycle pipeline](../../listen_pusher_pipeline.mdx#2-conversation-lifecycle-silence-timeout-path).

## Verification

- The [backend reprocess unit tests](https://github.com/BasedHardware/omi/blob/104384ad5c9b958b1edc0d1d6abaaff1f0569c4d/backend/tests/unit/test_reprocess_restore_visibility.py)
  cover both 502 classes, BYOK 429s, timeout 503 with `Retry-After`, the
  switch-off and unexpected-error 500s, and one hourly slot and one app usage
  record across a failed attempt and successful retry. The
  [backend unit suite passed at the fix head](https://github.com/BasedHardware/omi/actions/runs/46195674500/job/141139306643).
- The [Flutter reprocess outcome tests](https://github.com/BasedHardware/omi/blob/104384ad5c9b958b1edc0d1d6abaaff1f0569c4d/app/test/providers/conversation_detail_reprocess_outcome_test.dart)
  distinguish provider-account and hourly-limit 429s, preserve the 502
  failure outcome and exercise the single delayed retry for a typed 503.
  [Conversation detail widget tests](https://github.com/BasedHardware/omi/blob/104384ad5c9b958b1edc0d1d6abaaff1f0569c4d/app/test/widgets/conversation_detail_transcription_pending_page_test.dart#L433)
  verify the localized provider-account message.
  [Dart Analyze & Tests passed at the fix head](https://github.com/BasedHardware/omi/actions/runs/46195674456/job/141136647875).
- Live verification is pending rollout. Health records the read in SCA-4388
  using `run.googleapis.com/requests` for `POST /v1/conversations/:id/reprocess`.
  For an observed typed failure, record the request timestamp and status, the
  matching warning (including the empty-result class when applicable), and the
  next tick's `at` and `routes` read for 500s attributed to
  `ExplicitAppSelectionFailedError`. SCA-5082 tracks the two post-serve
  route ticks.
