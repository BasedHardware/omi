# Review API

| Rule | Test |
| --- | --- |
| Dark Review returns 404 before query decoding. Enabled project listing requires the project type. | `TestReviewAdmissionAndProjectType` |

TestOpenLoops in cmd/apidreplay compares the Python review surface and
open-loop switches, zone precedence, next-day boundary, one-day fallback,
card filtering, deletion gate and rate counter. Record unit open-loops into
../backend-go/cmd/apidreplay/testdata/open-loops from backend. The producer
uses the local noon split. Only a missing day allows an older pending card.

## Conversation entities

TestConversationEntities in cmd/apidreplay compares the Python route against
a real Firestore snapshot. Record conversation-entities in
../backend-go/cmd/apidreplay/testdata/conversation-entities from backend.
To keep recordings compact, serialize each case with json.dumps using
ensure_ascii=False, separators=(',', ':') and a trailing newline. Regenerate
the checksums with parity.port_goldens.snapshot.write_manifest.

Use product visibility and check deletion markers for the document ID and
any different stored ID. Select up to four explicit associations first.
Only fill remaining places with direct or memory citations. Sort within
each group and again after selection. Redirects share terminal reads.
The query ceiling includes the extra truncation probe. Marker failure
is a 503. After visibility succeeds, budget exhaustion returns the
selected entities and X-Omi-List-Truncated.

## Remaining Python work

Keep the item and entity page flows on Python. The item GET enriches
candidates and commits offers before ranking. The entity page can also
offer questions. A read-only registration would skip those receipts.
The v1 item list and v1 item answer have no direct caller in the checked
clients. The app uses v2 for both.
