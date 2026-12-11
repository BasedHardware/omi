# Request: bytes in a parity case

To: `wave0-cloud-harness`. From: `gp-12-edge`.

## What

`parity-case/v1` describes JSON only: `when.json`, `respond.json`, `then.body`. Four things in
this unit are bytes.

| Where | Needed | Used by |
| --- | --- | --- |
| `given.providers[].respond` | a binary body with headers: `{"status":200,"headers":{"content-type":"image/png"},"body_base64":"…"}` | the map provider answers with a PNG |
| `given.redis` | a binary value with a TTL: `{"<key>":{"base64":"…","ttl_seconds":604800}}` | a cached render (the cache-hit case) |
| `when` | a body that is not JSON: `"text":"{\"event_id\":"` with the case's own `content-type` | a malformed body; a retired POST whose body is never read |
| `then.body` for `image/png` | compared as decoded pixels (width, height, RGBA), not as bytes | departure E7: Go's PNG encoder is not Pillow's |
| `then.body` for `text/plain` | compared as a string; for `GET /metrics` only status and content type are comparable | each runtime exposes its own registry |

`then.redis_after` (keys written, with TTL) would let the cache write and the lock release be
asserted; today a case sees neither.

## What exists meanwhile

The cases that need these are written and wait under
`backend-go/docs/ports/edge/pending-cases/`, outside the corpus so the manifest's denominator
does not count a case that cannot be recorded. Their behaviour is covered by Go tests against
Python-generated vectors (`internal/adapters/edgestore/pins_test.go` compares the drawn image
with Pillow's pixel for pixel).
