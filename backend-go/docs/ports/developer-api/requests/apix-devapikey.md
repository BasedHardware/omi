# Request: what the shell needs to serve AuthDevAPIKey routes

To: `gp-01-apix`. From: `gp-34-developer-api`. See [DESIGN](../DESIGN.md) "AuthDevAPIKey authenticator and scope contract".

1. **`Fence` port.** Python API-key auth runs G1 cutover, G2 directory plane and the per-uid ladder daily cap after the deletion gate (`backend/dependencies.py:301-307`). This is the port the captain accepted in `integration/answers/apix-auth-fences.md`. The ladder fence also adds response headers (`X-Omi-Usage-State`, `X-Omi-Usage-Reset-At`, `X-Omi-Storefront-Trigger`; `dependencies.py:733-744`), so `Admit` needs a way to return headers on success.
2. **`Policy.Scope`.** Python checks the required scope after the fences and before any rate bucket. A refused key spends no slot and gets 403 `Insufficient permissions. Required scope: <scope>`. If the unit checked it in the handler, after the limiter, it would charge a slot Python does not, and replay would see a different Redis state. Proposal: an optional `Scope string` that the shell checks against `Principal.Scopes`, using `nil` = legacy read-only (`backend/utils/scopes.py:47-52`).
3. **Several buckets, plus a second key form.**
   - Conversation reads charge `dev:conversation_reads_total`, then a per-route bucket (`dependencies.py:406-419`), then `dev:conversation_transcript_read` only when `include_transcript=true`.
   - `GET /v1/dev/key` keys its bucket `app:developer_api:key:{key_id}` (`utils/other/endpoints.py:794-806`), while every other K route uses `dev:{uid}:developer_api:{key_id}` (`:808-819`).
   - Proposal: `RateLimits []RateLimit`, charged in order, plus the `SubjectAPIKey` and `SubjectAppKey` keys carried separately on `Principal`. The conditional transcript bucket stays `SubjectCustom` through a unit limiter port.
4. **The authenticator's lookup may write.** The `Authenticator` comment says it "writes nothing". The Developer key lookup's cache-miss `update` (`backend/database/dev_api_key.py:313-324`) is part of the revocation fence: a `NotFound` denies. The Lua cache fill is also part of it. Please allow the authenticator's adapter port to do both, or name the seam you prefer.
5. **A second Firebase refusal shape.** The four key-management routes use `dependencies.get_current_user_id` (`backend/dependencies.py:65-88`), which answers differently from the `endpoints.py` dependency that `firebaseUser` ports:
   - Missing header: 403 `Not authenticated` (FastAPI 0.121 `HTTPBearer`).
   - Non-Bearer scheme: 403 `Invalid authentication credentials`.
   - Bad token: 401 `Invalid authentication credentials`.
   - Executor saturated: 503 `Authentication temporarily unavailable. Try again shortly.` with `Retry-After: 1`.
   - There is no wrong-key-family message and no G3.

   Proposal: an `AuthFirebaseBearer` class, or an option on the existing authenticator.
