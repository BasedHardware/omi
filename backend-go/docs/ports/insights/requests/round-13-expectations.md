# Round 13 Insights expectation request

Please approve an `expect_go` entry for `insights-advice-create-malformed-json`
if this case joins the official corpus. Preserve its recorded Python `then`.
Change only `/cost/firestore_reads` from 0 to 1 in the Go expectation.
The HTTP 422, validation location and type, zero writes and deletes, no
document changes, and no outbound effects match.

The request is `POST /v1/advice` with JSON content type, the synthetic
`uid-test-insights` bearer, the body `{"content":`, and an empty Firestore seed.
The Python recorder observed no reads. FastAPI rejected malformed JSON before
running its auth dependency. Go's approved [shared admission order](../../apix/DESIGN.md)
reads the deletion marker before calling the Insights decoder. Both returned
`json_invalid` at `["body", 11]` under the existing validation normalization.
The Go read was an admission read, so the D1 transactional accounting rule
does not apply.

The lane keeps this case's admission-order difference outside the scoring
corpus pending the Captain's decision.
