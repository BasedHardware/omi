# Authsession Go expectations for Captain review

Base `f310f4d4638f`. Keep the Python recorder's `then` as observed.
After the harness records the remaining OAuth cases and the Go unit
replays, use the deltas below to review any `expect_go` entries.

| Design | Case IDs (prefix `authsession-`) | Approved Go behavior to retain |
| --- | --- | --- |
| A1 | `authorize-http-bad-port-refused`, `authorize-http-userinfo-refused`, `authorize-http-nonascii-refused` | 400 before a session write. The port and userinfo cases report `HTTP redirect_uri must point at loopback (localhost, 127.0.0.1, or ::1)`. The non-ASCII case reports `redirect_uri is malformed`. |
| A2 | `authorize-unlisted-scheme-refused` | 400, `redirect_uri scheme 'example-unlisted' is not permitted`, before a session write. |
| A3 | All seeded callback cases that reach session lookup, including `callback-google-session-taken` and provider refusal cases | `redis_after` for the supplied session key is null even if the exchange fails. Python reads the session without consuming it. Denials before lookup leave the session present in both runtimes. |
| A5 | `authorize-store-down`, `callback-store-down`, `token-store-down` | 503, `Sign-in is temporarily unavailable`, with `Retry-After: 5` and `Cache-Control: no-store`, without a provider call. Python's Redis wrapper returns null on a connection error. |
| A6 | `callback-google-missing-code` | 400, `Failed to exchange Google code`, with an empty effects list. Python calls the token endpoint. A3 also applies. |
| A7 | `token-identity-needs-confirmation` | 502, `Failed to generate authentication token`, after one Firebase sign-in effect, with no custom token. |
| A8 | `token-access-token-reserved-chars` | One Firebase sign-in effect whose `postBody` URL-encodes values individually. The encoded effect should have its own Go digest. |
| A9 | Successful callback and token cases | The callback adds `Cache-Control: no-store` and `Referrer-Policy: no-referrer`. The token adds `Cache-Control: no-store` and `Pragma: no-cache`. The fixture's `go_only_headers` can assert absent-in-Python additions without replacing the rest of the outcome. |
| A11 | `callback-google-session-for-apple` | 400, `Invalid auth session`, with no provider call. A3 also applies. |
| A12 | `token-legacy-grant-refused` | 400, `Invalid or expired code`. The stored grant is consumed. Python still redeems the unbound record. |

A4 needs a concurrent redemption test. The single-request expired-code
case has the same result in both runtimes. A10 concerns the closed
telemetry reasons and is exercised by the Go tests.

For A5 apply the status and header deltas only when the outage fixture
can be recorded. For A7 match the response after the synthetic signer is
installed. A Python signer setup failure can otherwise return the same
502 without testing Python's decision about Firebase's response.
