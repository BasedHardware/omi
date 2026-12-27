# Chat session HTTP rules

| Rule | Test |
| --- | --- |
| Missing or null patch fields leave values alone. Explicit false and empty titles reach the store. | `TestDecodeSessionPatchUsesExplicitFalseAndEmptyTitle` |
| Title length counts Unicode code points. Malformed bodies and invalid page bounds produce 422. | `TestDecodeSessionValidation` |
| Session scope takes priority. A reconcile cursor must be a single document ID. | `TestDecodeHistoryValidation`, adapter `TestHistoryOffsetReconcileAndCount` |
| UTC timestamps use the Python wire precision. | `TestTimestampUsesPythonMicroseconds` |

## Mobile chat records

The separately selectable `chat-data` unit serves history, shared links,
reports, device tool results, block validation and the retired prompt and
deferral outboxes. Generation, ratings and desktop saves stay in Python.
No deployment selects this unit. Check the read budget again before moving
ratings or desktop saves, particularly across separate fenced commits.

Mobile paging skips automatic and reported rows before applying the offset.
Malformed rows consume a slot before model validation. The public response
declares only the sender name, count and four excerpt fields. The report
handler preserves Python's success response when the parent is absent and
the batch cannot commit. Prompt and deferral acknowledgments schedule no work.

Run `TestChatData` in cmd/apidreplay using the
[comparison instructions](../memories/README.md#refresh-the-python-comparisons)
with `unit=chat-data` and `-run '^TestChatData$'`. The archive includes all 238
inputs. Use the seeded owner for stable block and deferral IDs. The recording
uses an isolated Python worker per request with the application preloaded.
The Firebase directory and thumbnail signer have local doubles. Invalid
tokens run with local development disabled. Firestore and Redis changes
include activity, cache entries, rate limits and expirations. There is no
Postgres path.

| Request | Cases | Maximum Go reads | Maximum Python reads |
| --- | ---: | ---: | ---: |
| Message history | 47 | 16 | 17 |
| Shared excerpts | 27 | 6 | 6 |
| Create link | 19 | 7 | 7 |
| Report | 20 | 5 | 6 |
| Device result | 14 | 1 | 3 |
| Validate blocks | 61 | 8 | 10 |
| Deferrals | 16 | 3 | 4 |
| Materialize prompts v1 | 17 | 3 | 4 |
| Materialize prompts v2 | 17 | 3 | 4 |

The replay checks reads per request, including admission. A future rollout
needs the session and message indexes on plugin_id and descending created_at,
the message index on chat_session_id and descending created_at, and id lookup.
Use the Python Firestore project, deletion and source markers, workflow
control, history flags, Redis namespace, ENCRYPTION_SECRET, BUCKET_CHAT_FILES
and OMI_SHARE_BASE_URL. Check Firebase user lookup, object read and signBlob
grants, report updates and activity writes before allowing traffic.
