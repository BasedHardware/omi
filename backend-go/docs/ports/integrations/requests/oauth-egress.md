# Request: a fixed-host provider HTTP client, and a plugin-transport signer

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
logs a header or body. If the captain prefers to keep this inside the unit's adapter, say so and
the adapter owns it.

## Row 33 (`POST /v1/oauth/token`): Plugin Transport v2

Python at `a09850cd62d`, relative to `backend/`:

- `plugin_transport(app.id)` reads `OMI_PLUGIN_TRANSPORT_JSON` (`utils/plugin_transport.py:171-200`).
  An absent registration keeps the legacy behaviour; a malformed one answers 503
  (`routers/oauth.py:202-207`).
- For a registered app, `setup_completed_url` becomes `transport.setup_url(url, uid, 'status')`
  (`routers/oauth.py:218-225`, `utils/plugin_transport.py:136-140`): `uid` and `omi_token` query
  parameters, where `omi_token` is an Ed25519 (`EdDSA`) JWT with `kid` header and claims `iss`,
  `aud` (app id), `sub` (uid), `scope`, `iat`, `exp` (bounded by `MAX_TTL[scope]`), `jti` and the
  launch binding (`path`, `query_sha256`) (`:106-126,131-134`). The key is `OMI_PLUGIN_SIGNER_JSON`
  `{kid, seed}`, refused unless it matches `OMI_PLUGIN_VERIFY_KEYS` (`:38-52`).
- That GET goes through `safe_request_target` and `get_pinned_delivery_client()`
  (`routers/oauth.py:226-233`, `utils/http_client.py:565-582`): keep-alive off, because a pinned dial
  presents another hostname and a pooled connection could skip TLS verification of the next target.
  Unregistered apps use `get_auth_client()`.
- The returned `app_home_url` is signed the same way with scope `setup` (`routers/oauth.py:278-286`).

Asked for:

1. A shared plugin-transport port (registry parse, URL validation against the trusted origin, JWT
   minting) owned once for `appscatalog` and this unit. `appscatalog` today refuses to mount when
   `OMI_PLUGIN_TRANSPORT_JSON` is set (`internal/api/appscatalog/config.go:33-47`); row 33 would do
   the same until the port exists.
2. `setup_completed_url` on `safehttp.PublicDial` with redirects off and no keep-alive reuse across
   pinned hosts, matching `get_pinned_delivery_client`.
3. **Access caveat.** Minting needs the Go runtime's service account to read the
   `OMI_PLUGIN_SIGNER_JSON` secret. That is an access change: it needs David's approval of that exact
   grant. This unit does not ask for it now. Recommendation: **row 33 stays on Python** until the
   signer port exists and the grant is approved and recorded; rows 32 and 25–31 do not depend on it.
