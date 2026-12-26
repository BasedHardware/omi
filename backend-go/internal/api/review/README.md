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

## Entity pages

The entity-pages unit reads the summary, linked conversations, facts and
project tasks under a shared 1,536-document ceiling. The pending identity
question can commit an offer before graph expansion. Keep the offer write
grant and ENCRYPTION_SECRET with the read grants. REVIEW_SURFACE_MODE,
Dream eligibility and memory visibility follow the service environment.

TestEntityPages in cmd/apidreplay checks the route, including the decrypted
offer and the partial page header. Use the same recording procedure as for
conversation-entities, with unit entity-pages. The comparison decrypts only
new offer payloads so random encryption nonces do not affect the result.

## Remaining Python work

Keep the item flows on Python. The item GET enriches candidates and commits
offers before ranking. The v1 item list and v1 item answer have no direct
caller in the checked clients. The app uses v2 for both.
