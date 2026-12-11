# devwebhook: realtime developer webhooks

Implements two of `cmd/pushd`'s ports with Python's `backend/utils/webhooks.py`:
`transcriptSink` as `realtime_transcript_webhook` and the `audio_webhook` `audioSink` as
`send_audio_bytes_developer_webhook`. The tests need Redis (`scripts/with-redis.sh`); every
endpoint is a local `httptest` server. The cross-language parity test also needs CPython 3.11
and the backend Python dependencies. It is skipped unless
`OMI_DEVWEBHOOK_PYTHON_REDIS_PARITY=1` is set; run it from `backend-go` with:

```sh
OMI_DEVWEBHOOK_PYTHON_REDIS_PARITY=1 ./scripts/with-redis.sh go test -run '^TestPythonRedisKeyParityForBothWebhookTypes$' -v ./internal/adapters/devwebhook
```

To also exercise Python-written audio settings through pushd's settings reader, session queue,
and delivery path, include the Firestore emulator and the cmd test:

```sh
OMI_DEVWEBHOOK_PYTHON_REDIS_PARITY=1 PYTHON311=/path/to/python3.11 ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -run '^TestPython(RedisKeyParityForBothWebhookTypes|WrittenAudioSettingsReachSessionAndAutoDisable)$' ./internal/adapters/devwebhook ./cmd/pushd
```

Per delivery, as Python: the toggle and URL are read from Redis
(`users:{uid}:developer:webhook_status:WebhookType.{type}`,
`users:{uid}:developer:webhook:WebhookType.{type}`), no cache. The enum prefix is part of
Python's key spelling for these settings. Requests go through `safehttp.PublicDial`, never
follow redirects, and share one Idempotency-Key across retries. Bookkeeping is Python's Redis state:
`dev_webhook_health:{uid}:{type}` (7-day hash, the same Lua script), auto-disable by setting
the toggle to `false` at the 100th consecutive failure, and the dead-letter list
`dev_webhook_dlq:{uid}` (newest 100, 7 days, the same JSON entry). The per-target circuit
breaker is process-local, as in Python.

| Rule | Test |
| --- | --- |
| The transcript body is httpx 0.28's `json=` encoding of `{segments: [transcript_segment_for_client], session_id: uid}`: hidden fields dropped, key order kept, a repeated key at its first position with its last value, non-ASCII raw. The dead-letter copy is `json.dumps` ASCII. | `TestTranscriptBodyMatchesHttpxAndTheDeadLetterMatchesJSONDumps` |
| The transcript goes to the stored URL with `uid` replacing any `uid` query (Python's `_append_query_params`). A 200 whose JSON `message` is longer than 5 characters notifies the user; success resets health. | `TestTranscriptPostsTheClientProjectionWithUIDAndNotifiesALongMessage` |
| Nothing is sent unless the toggle is exactly `true` and the setting has a URL. | `TestNothingIsSentUnlessTheWebhookIsToggledOnWithAURL` |
| 3xx, 408, 429, 5xx and transport failures retry after 1, 5 and 30 s with one Idempotency-Key; other 4xx are final at once. The final failure is dead-lettered and counted in health. | `TestRetriesFollowPythonsScheduleAndADeterministic4xxIsFinal` |
| Audio goes out in one-second chunks with `sample_rate` and `uid` in the query, and stops at the first non-2xx. Its dead letter has a null payload. | `TestAudioPostsOneSecondChunksWithSampleRateAndStopsAtTheFirstFailure` |
| Audio is not sent for a uid, sample rate or URL that Python's field and URL checks refuse. | `TestAudioRefusesWhatPythonsFieldAndURLChecksRefuse` |
| The 100th consecutive failure turns the Python-spelled toggle off and notifies the user once. | `TestTheHundredthFailureDisablesTheWebhookAndNotifiesOnce`, opt-in `TestPythonRedisKeyParityForBothWebhookTypes` |
| Five failed deliveries to one target (URL up to `?`/`#`) open its breaker. | `TestFiveFailedDeliveriesOpenTheTargetsBreaker` |
| A loopback or private target is refused before any request, as Python's synthetic 400: no retry, dead-lettered. | `TestALoopbackTargetIsRejectedWithoutARequest` |
| Audio deliveries for one uid never overlap, and the lock table empties. | `TestAudioDeliveriesForOneUserAreSerialized` |
| A cancelled delivery writes no health or dead letter, as Python's `CancelledError` skips them. | `TestACancelledDeliveryRecordsNoHealthOrDeadLetter` |

Known differences, at the edges: Python bounds connect (2 s), write and read (30 s each)
separately; this adapter bounds connect at 2 s and the whole request at 30 s. A response
body over 64 KiB carries no `message`. A Redis failure while counting a failure reports "no
disable" without Python's non-Lua fallback (which exists for fakeredis). Notifications go to
the `Notifier` port, which `cmd/pushd` fills with [`pushdfcm`](../pushdfcm/README.md) under `PUSHD_FCM=live`.
