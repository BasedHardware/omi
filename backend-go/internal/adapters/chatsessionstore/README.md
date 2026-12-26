# Chat session Firestore rules

| Rule | Test |
| --- | --- |
| Session headers preserve legacy defaults and app aliases under an authenticated owner fence. | `TestSessionRoutesUseOwnerAndLegacyShape` |
| Visible offsets and stable cursors advance across reported, automatic and malformed rows. Counts exclude reported rows. | `TestHistoryOffsetReconcileAndCount` |
| Enhanced text requires successful authenticated decryption. Without a signer, an uncached thumbnail refuses the page and increments the refusal counter. | `TestEnhancedHistoryAndThumbnailRefusal`, `TestRedisURLCacheIsPythons` |
| Files, memories, evidence, `chart_data` and metadata thumbnails answer as Python's route does: same bytes, same skipped messages, same cache writes, reads at most Python's plus the deletion fence (`scripts/parity/reconcile_oracle.py` runs Python's route on the emulator). | `TestReconcileReplay` |
| Clear preserves unrelated rows and commits counter and context updates with each deletion batch. | `TestClearAdjustsContextAndIsRepeatable`, `TestConcurrentClearCountsOneRemoval` |
| Cascade resumes across batch boundaries, is idempotent, and refuses deletion-marked owners. | `TestCascadeAcrossTransactionBoundaryAndFence` |
| A report rechecks the account marker at commit, including after HTTP admission. | `TestReportRefusedAfterAdmission` |
| Device results use the Python JSON byte length, including escaped non-ASCII characters. | `TestDeviceLimitUsesSerializedBytes` |
| Journal writes check the account fence before changing the session count. | `TestSaveDuringDeletion` |
| Invalid stored dates retain FastAPI's response-validation failure. | `TestMalformedSessionDate` |

## Firestore reads per request

The table shows minimum and maximum reads across HTTP 200 fixtures, including
admission. It describes the recorded data sizes and cache states. It is not
a production forecast. The separate desktop oracle omits auth on Python.
Run the chat replay with `-v -count=1` for each fixture's paired counts.
Multiple fenced commits account for extra reads on ratings and clears.
The Python membership cache can also avoid a read on warm channel lists.

| Route | Cases | Python | Go |
| --- | ---: | ---: | ---: |
| `DELETE /v2/chat-sessions/{id}` | 15 | 5–10 | 5–11 |
| `DELETE /v2/desktop/messages` | 17 | 5–10 | 5–13 |
| `GET /v2/chat-sessions` | 26 | 4–8 | 3–7 |
| `GET /v2/chat-sessions/{id}` | 2 | 4 | 3 |
| `GET /v2/desktop/messages` | 17 | 4–6 | 3–5 |
| `GET /v2/desktop/messages/reconcile` | 17 | 4–6 | 3–5 |
| `GET /v2/messages` | 25 | 5–8 | 4–7 |
| `GET /v2/messages/shared/{token}` | 9 | 1–5 | 1–5 |
| `PATCH /v2/chat-sessions/{id}` | 3 | 5 | 3 |
| `PATCH /v2/desktop/messages/{id}/rating` | 9 | 5–6 | 8–10 |
| `PATCH /v2/messages/{id}/rating` | 21 | 6–7 | 5–10 |
| `POST /v1/chat-first/blocks/validate` | 56 | 3–10 | 1–9 |
| `POST /v1/chat/deferrals` | 4 | 4 | 3 |
| `POST /v1/chat/materialize-prompts` | 5 | 4 | 3 |
| `POST /v2/chat-sessions` | 2 | 3 | 2 |
| `POST /v2/chat/materialize-prompts` | 5 | 4 | 3 |
| `POST /v2/desktop/messages` | 15 | 4–6 | 3–7 |
| `POST /v2/messages/{id}/report` | 5 | 6 | 5 |
| `POST /v2/messages/device-tool/{call_id}/result` | 2 | 3 | 1 |
| `POST /v2/messages/share` | 4 | 5–7 | 5–7 |
