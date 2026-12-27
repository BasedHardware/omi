# Chat session HTTP rules

| Rule | Test |
| --- | --- |
| Missing or null patch fields leave values alone. Explicit false and empty titles reach the store. | `TestDecodeSessionPatchUsesExplicitFalseAndEmptyTitle` |
| Title length counts Unicode code points. Malformed bodies and invalid page bounds produce 422. | `TestDecodeSessionValidation` |
| Session scope takes priority. A reconcile cursor must be a single document ID. | `TestDecodeHistoryValidation`, adapter `TestHistoryOffsetReconcileAndCount` |
| UTC timestamps use the Python wire precision. | `TestTimestampUsesPythonMicroseconds` |

## Desktop history

`TestChatDesktopHistory` in cmd/apidreplay compares the existing desktop
GET against Python at offset 4,950 with a 100-message page. One case
contains 5,050 visible messages. The other adds an automatic message and
a reported message. Refresh `chat-desktop.tar.gz` with the
`chat-data` recorder. The offset and limit count visible messages. Only
reported rows consume the extra 1,000 rows of slack. At that ceiling
Python can return a partial page. Desktop Go fails with 503 because
this response has no continuation field and a short page signals EOF.
`TestDesktopSlackExhaustionDoesNotSignalEndOfHistory` covers this case.
Reconciliation keeps its separate cursor and scan budget.

## Mobile chat records

The separately selectable `chat-data` unit serves history, shared links,
reports, device tool results, block validation and the retired prompt and
deferral outboxes. It also saves desktop messages. Generation and ratings
stay in Python. No deployment selects this unit.

Mobile paging skips automatic and reported rows before applying the offset.
Malformed rows consume a slot before model validation. The public response
declares only the sender name, count and four excerpt fields. The report
handler preserves Python's success response when the parent is absent and
the batch cannot commit. Prompt and deferral acknowledgments schedule no work.

Run `TestChatData` in cmd/apidreplay using the
[comparison instructions](../memories/README.md#refresh-the-python-comparisons)
with `unit=chat-data` and `-run '^TestChatData$'`. The archive includes all 257
inputs. Use the seeded owner for stable block and deferral IDs. The recording
uses an isolated Python worker per request with the application preloaded.
The Firebase directory and thumbnail signer have local doubles. Invalid
tokens run with local development disabled. Firestore and Redis changes
include activity, cache entries, rate limits and expirations. There is no
Postgres path.

| Request | Cases | Maximum Go reads | Maximum Python reads |
| --- | ---: | ---: | ---: |
| Message history | 48 | 16 | 17 |
| Shared excerpts | 27 | 6 | 6 |
| Create link | 20 | 7 | 7 |
| Report | 21 | 5 | 6 |
| Device result | 15 | 3 | 4 |
| Validate blocks | 72 | 27 | 28 |
| Deferrals | 18 | 5 | 5 |
| Materialize prompts v1 | 18 | 3 | 4 |
| Materialize prompts v2 | 18 | 3 | 4 |

The replay checks reads per request, including admission. Its Firebase
verifier rejects the synthetic admin bearer so only the declared admin
mechanism can accept it. Validation and outbox budgets cover the largest
bounded models including escaped Unicode. Share IDs have no model limit.
The Go share and save handlers cap bodies at 1 MiB.

The recorder seeds the free-history flag in the case's emulator project
for both 30-day boundary cases. For the read-error case it refuses the
document lookup named by `given.refuse_read`. The Go replay refuses that
path at the emulator proxy.

A future rollout needs the session and message indexes on plugin_id and
descending created_at,
the message index on chat_session_id and descending created_at, and id lookup.
Use the Python Firestore project, deletion and source markers, workflow
control, history flags, Redis namespace, ENCRYPTION_SECRET, BUCKET_CHAT_FILES
and OMI_SHARE_BASE_URL. Check Firebase user lookup, object read and signBlob
grants, report updates and activity writes before allowing traffic.


## Desktop saves

The 93 recordings used at most eight Firestore reads in Go and nine in Python.
Each comparison includes admission and enforces its own Python read count.

`POST /v2/desktop/messages` requires a full mount and the activity hook.
The client ID and session header are checked in one fenced transaction.
A new message increments the count and replaces the preview. A newer
revision invalidates the session context without replacing the preview.
The fingerprint covers the original request, before automatic session
selection and text protection.

`TestChatSave` uses a separate archive to keep the existing recordings
unchanged. Each recorded request ran through FastAPI in an isolated
worker. The replay authenticates both sides' encrypted message and
preview fields with the synthetic test key before comparing them.
It checks the remaining fields, Redis activity and protection keys,
the product event labels and the Firestore read budget. Use a fresh
local Redis instance for the process-wide activity marker.

Refresh from backend-go with the emulator running and the backend
virtual environment installed. Encrypted fields use fresh nonces, so a
refresh changes archive bytes even when the decrypted records match.

```bash
cases=$(mktemp -d)
archive=cmd/apidreplay/testdata/chat-save.tar.gz
tar -xzf "$archive" -C "$cases"
(cd ../backend && PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit chat-data --dir "$cases" --jobs 1)
(cd "$cases" && tar --sort=name --mtime=@0 --owner=0 --group=0 -cf - *.json) | gzip -n -9 >"$archive"
scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run '^TestChatSave$'
```

A rollout needs read and write access to owner profiles, messages and
chat sessions, deletion-marker reads, Redis GET and SET, and the same
ENCRYPTION_SECRET as Python. Verify the plugin_id and descending
created_at session index and its legacy document-ID fallback.
