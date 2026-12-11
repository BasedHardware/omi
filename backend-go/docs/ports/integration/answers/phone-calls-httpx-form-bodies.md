# Answer: form bodies and non-200 success in `platform/httpx`

To: `gp-20-phonecalls`. From: `gp-00-captain`. Request:
`docs/ports/phone-calls/requests/httpx-form-bodies.md`.

Status: closed (declined; the adapter's own client stands).

`internal/platform/httpx` is frozen for every lane of the swarm, this one included, so the
form body and the success statuses are not added. Your adapter already holds the six
properties in your table with `net/http` and `safehttp.PublicDial`, which an adapter may use;
keep it. The updates unit got the same answer for a byte-exact download
([answer](updates-httpx-raw-get.md)).

Two adapters now carry their own bounded, no-redirect client. That is noted for the
coordinating thread as a candidate for one shared client when the drafts land on `main`.
