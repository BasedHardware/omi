# pushdfcm: push notifications for pushd

Implements `send_notification(uid, title, body)` from `backend/utils/notifications.py` for
`cmd/pushd`. It is the `devwebhook.Notifier` behind the developer webhooks' `message`
replies and auto-disable notice. Tests run against a local `httptest` FCM; the token store
tests need the Firestore emulator (`scripts/with-firestore.sh`).

Per call, as Python: the body goes through `to_plain_text`; the tag is the first 16 hex
digits of `md5("uid:title:body")`; the owner's deletion marker, the tokens in
`users/{uid}/fcm_tokens` (document-id order) and the legacy `users/{uid}.fcm_token` are
read in one fenced transaction; one FCM v1 `messages:send` per token, all at once, under
firebase_admin's urllib3 retry policy; tokens whose final code is in
`PERMANENT_FAILURE_CODES` are deleted.

`testdata/generate.py` writes `testdata/golden.json` from Python's real functions: 4050
`to_plain_text` inputs, and seven `send_notification` batches sent through the real
firebase_admin 6.5.0 `send_each` to a scripted local FCM.

| Rule | Test |
| --- | --- |
| `PlainText` equals `to_plain_text` on every golden input, including the backreference and lookaround steps RE2 cannot express. | `TestPlainTextMatchesPython` |
| Every golden batch gets the same requests (path, `X-GOOG-API-FORMAT-VERSION`, JSON body), attempts per token, final code per token, success count and removed tokens. This includes `UNREGISTERED` details on any status, `NOT_FOUND` from the body or the HTTP status, 429 with `Retry-After`, five attempts on 500/503, a non-JSON 200 as `UNKNOWN`, and a malformed error body aborting the whole batch with nothing removed. | `TestNotifyMatchesPythonSendNotification` |
| A deleting owner is suppressed and a tokenless owner sends nothing, without an error; a token read failure is the only error returned; more than 500 tokens sends nothing. | `TestNotifySuppressesADeletingOwnerAndReportsOnlyTokenReadFailures` |
| A token rotated during delivery survives cleanup alongside retryable devices, even when another device is permanently stale. | `TestNotifyRotatedTokenSurvivesPartialFailure` |
| A failed token cleanup is counted and swallowed. | `TestNotifySwallowsAFailedCleanup` |
| Waits between attempts are 0, 1, 2, 4 s, or a positive `Retry-After` (seconds or HTTP date). | `TestRetriesFollowFirebaseAdminsUrllib3Policy` |
| A transport failure is retried once, then is `UNAVAILABLE`; a request past its timeout is `DEADLINE_EXCEEDED`; a cancelled caller stops. | `TestATransportFailureIsRetriedOnceAndClassified`, `TestASlowFCMIsADeadlineAndACancelledCallerStops` |
| Error bodies are classified as firebase_admin's parser does, including the shapes it raises on. | `TestClassifyMirrorsFirebaseAdminsErrorParser` |
| Tokens are read in Python's order with the legacy token last and not repeated; a deletion marker refuses the read. | `TestTokensReadsLikeGetAllTokens`, `TestTokensStopsPastTheSendEachLimit` |
| Removal deletes only the owner's documents holding a listed token, and is fenced. | `TestRemoveDeletesOnlyTheOwnersListedTokens` |
| A token created in the last 10 minutes survives "not registered", and no other refusal. | `TestRemoveKeepsAFreshTokenOnlyWhenNotRegistered` |
| The collapse tag is MD5, checked against `crypto/md5`. | `TestMD5MatchesTheStandardLibrary` |

Known differences, at the edges:

- Python's `remove_bulk_tokens` is a collection-group query, so it also deletes another
  account's document holding the same token. This adapter deletes only under the owner it is
  fenced on.
- Each attempt is bounded at 30 s; firebase_admin allows 120 s each for connect and read.
- urllib3 allows one connect retry and one read retry; this adapter retries any transport
  failure once.
- An unparseable `Retry-After` falls back to the backoff; urllib3 raises `InvalidHeader`.
- A response body over 64 KiB is `UNKNOWN`.
- `X-FIREBASE-CLIENT` is `omi-pushd`, not `fire-admin-python/6.5.0`.
- The PostHog `Push Token Status: invalidated` event is not sent; removals show in
  `omi_pushd_fcm_device_sends_total{code="NOT_FOUND"}`.
- The lint contract bans `crypto/md5`, so `md5.go` implements the digest.
