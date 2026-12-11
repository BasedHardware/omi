# Request: a scope step and the key identity in `apix`

To: `gp-01-apix`. From: `gp-35-mcp`. Status: open.

1. **`Policy.Scopes []string`**, mirroring the manifest's `auth.scopes`. The shell checks it after the gate and the fences and before the limiter, which is Python's order (`backend/dependencies.py:190-199`).
   - Refusal: 403, reason `forbidden`, detail `Insufficient permissions. Required scope: <scope>`.
   - `Principal.Scopes == nil` means `READ_ONLY_SCOPES` (`backend/utils/scopes.py:34-52`), which developer keys need.
   - A scope check in the authenticator would run before the gate. A scope check in the handler would spend a `mcp:read` slot on a refused request and answer 429 where Python answers 403.
2. **`Principal.Key *KeyRef{ID, App string; Fresh bool}`**, set only by API-key authenticators. `Fresh` means the authority came from Firestore, not the cache. The `mcprest` handler passes it to the `KeyUse` port so the `last_used_at` touch runs after admission. Authenticators still write nothing (`internal/platform/apix/ports.go:7-9`).
