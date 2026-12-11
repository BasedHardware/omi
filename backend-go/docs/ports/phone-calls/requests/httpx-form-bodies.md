# Request: form bodies and non-200 success in `platform/httpx`

To: the owner of `internal/platform/httpx`. From: `gp-20-phonecalls`.

Twilio's REST API takes `application/x-www-form-urlencoded` bodies and HTTP Basic
credentials, answers 201 to a created validation request and 204 to a delete, and puts its
error code in a JSON body on a 4xx. `platform/httpx` sends JSON and treats only 200 as
success, so `internal/adapters/twilio` uses `net/http` directly with an injected
`http.RoundTripper`, as `internal/adapters/devwebhook` does.

What the adapter does by hand, and would take from `httpx` if it offered it:

| Property | Where it is today |
| --- | --- |
| no redirect is followed | `twilio.New`: `CheckRedirect` returns `http.ErrUseLastResponse` |
| every response body is bounded (1 MiB) | `client.go`, `responseLimit` |
| one timeout per call, from config | `twilio.Config.Timeout` |
| no retry: a paid call is never repeated by the client | `client.go`; the family decides what a failure means |
| a failure carries the status and Twilio's numeric code only, never remote text | the three sentinels in `internal/api/phonecalls/types.go` |
| connections only to public addresses | the binary's transport, `safehttp.PublicDial` (`requests/registration.md`) |

Asked for: a form-encoded request and a caller-supplied set of success statuses in `httpx`.
Until then nothing is blocked; the adapter is complete and tested against a loopback stub
with hand-written fixtures (`internal/adapters/twilio/testdata/`).
