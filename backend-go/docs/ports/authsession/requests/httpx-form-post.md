# Request: a form-encoded request in `platform/httpx`

To: `gp-00-captain`. From: `gp-15-authsession`.

**What.** A way to send `application/x-www-form-urlencoded` through `httpx.Client`, and a
transport option to turn keep-alive off.

**Why.** Google's and Apple's token endpoints take form bodies. `httpx.Request.Body` is
always JSON-marshalled, so `internal/adapters/oauthproviders` owns a second `net/http` client
(`client.go`). Python turned keep-alive off for these hosts after stale pooled sockets failed
sign-ins (`backend/utils/http_client.py:596-615`); a Go POST is not replayed by the
transport, so the same applies.

**Signature wanted.**

```go
// Form, when non-nil, is sent as the body in the order given, encoded as Python's urlencode
// does. Body must then be nil.
type Request struct { ...; Form [][2]string }

// NewWith returns a client with options: WithoutKeepAlive(), WithDial(dial).
func NewWith(base string, timeout time.Duration, c clock.Clock, opts ...Option) (*Client, error)
```

**Until then.** The adapter's own client: keep-alive off, 10 s and 2 s bounds,
`safehttp.PublicDial`, typed errors that carry no remote text or URL.
