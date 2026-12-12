# Request: an operator principal in `apix`

From lane `gp-40-support-admin`, 2026-12-11. For: `gp-01-apix`.

Contract: `../DESIGN.md`, section "Unified operator-auth contract".

## 1. `AuthSupportCaller` semantics and authenticator

Define the class as Python's support role (`backend/utils/support_auth.py:11-38`):

- a Firebase ID token in `Authorization: Bearer`
- `supportData/{uid}.role == "support:read"`
- an optional `expires_at`, which must be timezone-aware and in the future

Its kind is `KindService`, not `KindEither` (`internal/platform/apix/policy.go:91`): the caller is the operator, never the tenant. The role read happens on every request, with no cache. Refusals use Python's bodies:

- 401 `Invalid support authentication`
- 403 `Support access denied`
- 503 `Support authorization unavailable`

Wire it in `cmd/apid/auth.go` next to the Firebase verifier.

## 2. Admin key read from one header

This unit's admin routes read `X-Admin-Key` only. `AdminKey.Authenticate` also reads `Secret-Key` (`auth_admin.go:42-45`). Proposed: a policy field or a second class that names the single header. Neither may change the behaviour of existing `AuthAdminKey` routes.

The comparison must not reveal the key's length. `subtle.ConstantTimeCompare` returns early on a length mismatch (`auth_admin.go:46`). Compare HMAC-SHA256 of the presented and configured values under a per-process random key, and refuse a presented value over 1 KiB before hashing (`../DESIGN.md` C2). Existing routes may adopt this too; it changes no status or body.

## 3. Operator identity on the principal

```go
type Principal struct {
    // ...
    // Operator is set for AuthAdminKey and AuthSupportCaller; nil otherwise.
    Operator *Operator
}
```

The authenticator fills in `Mechanism`, `Principal` (`admin_key:<ADMIN_KEY_ID>` or the Firebase uid), `Actor` and `ActorVerified`.

- **`Actor`:** from `X-Admin-User`, one line of 1–64 bytes. A missing or invalid value is refused with 403 `operator_required`.
- **`ActorVerified`:** true only when `X-Admin-Assertion` carries a Firebase ID token whose uid equals `X-Admin-User` and has `adminData/{uid}`. The token check covers signature, `aud` equal to the Firebase project id, `iss` equal to `https://securetoken.google.com/<project>`, and `exp`/`iat`/`auth_time`, as `internal/adapters/firebaseauth/verifier.go` already does. It must also check **revocation**: the account is not disabled, and `auth_time` is not before its `tokensValidAfterTime`, which is the Admin SDK's `VerifyIDTokenAndCheckRevoked`. The verifier has no revocation check today. Please add one as an opt-in for this check, without changing ordinary user auth.
- **Scope:** `ActorVerified` covers operator reads through this unit only. While M6 (`AuthAdminKeyUID`, `ADMIN_KEY_AUTH_ENABLED` default true) serves user routes, a key holder can read as any uid without a named actor. Retiring M6 is outside this unit.

Keeping this in the shell means a second admin unit cannot reintroduce an unattributed path. Existing `AuthAdminKey` users (telemetry, updates) opt in per route.

## 4. Missing-header status

Python answers 422 for a missing `X-Admin-Key` (FastAPI header validation). `apix` answers 403 (`rules/respond.go:128-133`). Preserve the dedicated unit's 422 for an absent header when moving it to the shared shell. Present invalid keys remain 403.

## 5. Where the audit port lives

The unit writes `support_actions/{id}` (schema `support_action.v1`) before access. If other admin units need the same record, the writer belongs in `internal/platform`. Decide where it lives. Until then it stays in `internal/adapters/supportadminstore`.
