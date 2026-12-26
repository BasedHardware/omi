# Chat session HTTP rules

| Rule | Test |
| --- | --- |
| Missing or null patch fields leave values alone. Explicit false and empty titles reach the store. | `TestDecodeSessionPatchUsesExplicitFalseAndEmptyTitle` |
| Title length counts Unicode code points. Malformed bodies and invalid page bounds produce 422. | `TestDecodeSessionValidation` |
| Session scope takes priority. A reconcile cursor must be a single document ID. | `TestDecodeHistoryValidation`, adapter `TestHistoryOffsetReconcileAndCount` |
| UTC timestamps use the Python wire precision. | `TestTimestampUsesPythonMicroseconds` |

## Mobile history and reports

The separate `chat-data` unit has no deployment selection. History uses the
explicit session or the most recent session by creation time, then falls back
to the app partition. Device results use the same Redis as Python's waiting
tool. Reports use the message's public ID, even when its document key differs.

The desktop save route shares this unit so that selecting the established
session unit alone never adds a journal writer. A retry checks identity before
the revision. A newer revision invalidates context without incrementing the
session count. The user activity marker uses Redis with a 14-day lifetime.
Device admission follows the reviewed manifest in `backend/route_policy_manifest.yaml`.
Keep generation and file upload on Python. The
session list includes visible channel links under the existing Python messaging
policy. Membership reads use the current owner snapshot. Thumbnail cache misses use
IAM signBlob on the attached identity and storage.objects.get in BUCKET_CHAT_FILES.
Use the default Python signed URL mode. Replay uses the same local GCS fixture
URLs and compares cache writes and expiry.

### Reproduce from backend-go

After recording, compact the JSON whitespace and refresh the manifest hashes
to keep the corpus small. The recorder's byte check uses expanded JSON.

```sh
for unit in chat-sessions chat-data chat-device chat-save chat-rating chat-share chat-first chat-attachments chat-blocks chat-thumbs chat-channels chat-smith; do
  (cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go \
    .venv/bin/python -m parity.port_goldens record --unit "$unit" \
    --dir "../backend-go/cmd/apidreplay/testdata/$unit")
done
python3 - <<'PY'
import json
from pathlib import Path
from parity.port_goldens.snapshot import case_files, write_manifest

for unit in ('chat-sessions','chat-data','chat-device','chat-save','chat-rating','chat-share','chat-first','chat-attachments','chat-blocks','chat-thumbs','chat-channels','chat-smith'):
    directory = Path('cmd/apidreplay/testdata') / unit
    commits = set()
    for path in case_files(directory):
        case = json.loads(path.read_text())
        commits.add(case['python']['commit'])
        path.write_text(json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n')
    commit, = commits
    write_manifest(directory, unit, commit)
PY
scripts/with-redis.sh scripts/with-firestore.sh go test -race ./cmd/apidreplay -run TestChat
```

Both rating clients write a message vote, an analytics snapshot, then a
best-effort feedback event. Desktop rejects zero and missing targets. Mobile
accepts both, takes platform and build from headers, and omits ledger events
for values outside -1 through 1. For traced mobile votes the adapter sends the
feedback after the ledger write when LANGSMITH_API_KEY or LANGCHAIN_API_KEY
is configured. The loopback replay compares the feedback request digest.
The Go client skips the Python SDK's transport discovery and sends once.

Share creation uses Firebase Auth and falls back to the owner profile. Replay
checks the lookup against a loopback Identity Toolkit server. Public previews
load the Redis grant, then check account and conversation visibility in a
single owner snapshot, including merged conversations and tool references.

Retired materialization and deferral endpoints only validate the request and
read the current control generation. Their replay keeps the fixture UID
because the returned UUIDv5 includes it. Both materialization envelopes are
empty. A deferral acknowledges release immediately.

Desktop clear and session deletion check the owner's legal hold before file
cleanup. The Files client uses OPENAI_API_KEY and the existing OPENAI_BASE_URL
when configured. Replay uses a local HTTP server and checks object order,
including video strips. In production the primary Firestore database must be
the deletion authority. Hold changes are checked again before metadata removal.

Block validation checks each reference in the authenticated tenant. Replay
covers task controls, source visibility, memory references and deterministic
block identifiers.

Desktop saves record chat_message_sent on success and payload conflicts, with
the bounded build, client kind and daily counters. Replay checks Prometheus
labels against Python. TestDailyChatThresholds covers the 128-build cap and
the seven daily crossings.

### Review before selection

The desktop and public clients have separate URL contracts. The general rating
PATCH has generated Swift and TypeScript clients. Flutter's first-party vote
uses the users analytics API. No caller was found for the four legacy v1
handlers in chat.py or the desktop greeting in chat_sessions.py.

Keep the following on Python until their dependencies are available.

* Message and voice streams, greetings, titles, generated replies and public
  conversation chat run generation. Mobile clear returns a new persisted greeting
  from the same helper and must keep the explicit session when supplied.
* HTTP transcription needs both audio decoders and PTT reservation, settlement
  and daily usage on every terminal path.
* Both upload paths need the same image bytes, document extraction, contact
  sheets, filmstrips, transcript handling, storage and provider upload order.
* Receipt undo needs all the inverse operations in utils/messaging/undo.py,
  including ledger corrections, reminder updates and conversation refresh.
  It claims a receipt once before applying the inverse.

Full-mode selection needs the normal apid write and activity grants, including
APID_READONLY_ACTIVITY=on for routes with read-only admission. Use the same
FIRESTORE_PROJECT, ENCRYPTION_SECRET and Redis database as Python. Redis needs
expiry, the rate limiter, and EVAL for device deliveries. Share creation uses
firebaseauth.users.get and OMI_SHARE_BASE_URL. Check Firestore permissions for
session and message mutations, attachment deletion, feedback and analytics,
and reads of account markers, holds, task control, channel membership and
linked entities. Reuse the message indexes on plugin_id or chat_session_id
then created_at descending, plus session indexes on plugin_id then created_at
or updated_at descending and plugin_id, starred, updated_at descending.

The reviewed Firebase-only declarations apply to device results, blocks and
deferrals. The test kit uses its synthetic bearer for Firebase. Deep offset
and automatic-prefix scans still stop at the existing 5,000-row ceiling.
The desktop history oracle expands repeated prefixes during seeding and
compares read counts without auth, allowing one additional owner-fence read.
