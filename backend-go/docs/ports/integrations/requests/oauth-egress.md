# Request: a fixed-host provider HTTP client

To: the captain / platform owner. From: `gp-36-integrations`.

`internal/platform/safehttp` covers developer-controlled URLs (public-address dial, breakers).
This unit also calls fixed provider endpoints with a credential attached:

| Provider | Endpoints |
| --- | --- |
| Google | `https://oauth2.googleapis.com/token`, `https://oauth2.googleapis.com/revoke`, `https://www.googleapis.com/calendar/v3/*` |
| X | `https://api.x.com/2/oauth2/token`, `https://api.x.com/2/oauth2/revoke`, `https://api.x.com/2/users/me` |

Asked for: one constructor `providerhttp.New(allow []Endpoint, ...)` whose `RoundTripper` refuses
any scheme, host or path prefix outside `allow`, refuses every redirect, bounds response bytes,
sets connect and total timeouts (Python uses 3 s connect and 15 s total for X,
`utils/x_connector.py:208,222`; 10 s for the generic flow, `routers/integrations.py:51`), and never
logs a header or body. The developer `setup_completed_url` (`backend/routers/oauth.py:218-239`)
stays on `safehttp.PublicDial` with redirects off. If the captain prefers to keep this inside the
unit's adapter, say so and the adapter owns it.
