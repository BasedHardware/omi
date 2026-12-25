# Request: a scope step, the key identity and the `Fence` slot in `apix`

To: `gp-01-apix`. From: `gp-35-mcp`. Status: open (rev 2).

1. **`Policy.Scopes []string`**, mirroring the manifest's `auth.scopes`. The shell checks it after the gate and the fences and before the limiter, which is Python's order (`backend/dependencies.py:190-199`).
   - Refusal: 403, reason `forbidden`, detail `Insufficient permissions. Required scope: <scope>`. A refused request spends no limiter slot.
   - **Nil versus empty is fail closed.**
     - `Principal.Scopes == nil` means `READ_ONLY_SCOPES` (`backend/utils/scopes.py:34-52`) **only when `Principal.Class == AuthDevAPIKey`**, which developer keys need.
     - `AuthFirebaseUser` is exempt: its scopes are nil by contract (`internal/platform/apix/types.go:50`), and a policy with `Scopes` does not accept that class.
     - For `AuthMCPKey` and every other scoped key class, nil scopes are denied with 403.
     - A non-nil empty slice `[]string{}` holds no scope and is always denied.
   - **Authenticator contract.** `AuthMCPKey` must always return non-nil `Scopes`. A key stored with `explicit_scopes: true` whose scopes normalize to nothing returns `[]string{}`, never `nil`.
   - **Tests.**
     - A shell unit test: an `AuthMCPKey` principal with nil scopes on a scoped route gives 403 with no limiter call.
     - A shell unit test: an `AuthDevAPIKey` principal with nil scopes passes a `goals.read` route and fails a scope outside `READ_ONLY_SCOPES`.
     - A parity case: an explicit-empty MCP key gives 403 on both Slice 1 routes, on Python and Go.
   - Why the shell owns this step: a scope check in the authenticator would run before the gate, and a scope check in the handler would spend a `mcp:read` slot on a refused request and answer 429 where Python answers 403.
2. **`Principal.Key *KeyRef`**, set only by API-key authenticators:

   ```go
   type KeyRef struct {
       ID, App string
       Hash    string // sha256 hex lookup hash; never the raw secret
       Fresh   bool   // authority came from Firestore, not the positive cache
       Fill    bool   // Python's cache_available: false if any marker read was unknown or the cache read was in ERROR mode
   }
   ```

   The `mcprest` handler passes it to the `KeyUse` port, so the `last_used_at` touch runs after admission and before any store read. `Fill` tells the touch whether it may fill the positive cache (`backend/database/mcp_api_key.py:372-399,492-503`). Authenticators still write nothing (`internal/platform/apix/ports.go:7-9`).
3. **The `Fence` step slot.** This is the port the captain already decided on (`docs/ports/integration/answers/apix-auth-fences.md`): `Fence.Admit(ctx, tenant, in) *Error`, run after the deletion gate and before the scope step and the limiter, in the order the binary supplies. Please add the slot so that it:
   - runs for every tenant principal class, **including `AuthMCPKey`**, not only `AuthFirebaseUser`, because Python runs G1 and G2 inside the MCP-key dependency too (`backend/dependencies.py:165-170`);
   - takes an empty list from `cmd/apid` until the G1/G2 adapters exist ([fence-gates](fence-gates.md)).
