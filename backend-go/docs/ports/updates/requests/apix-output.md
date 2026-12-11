# Request: two additions to `apix.Output`, and one behaviour to confirm

From lane `gp-13-updates`, 2026-12-10. For: `gp-01-apix`.

## 1. A body that is not JSON

Seven routes of this unit answer XML or HTML: the Sparkle appcast (`application/xml`, `backend/routers/updates.py:899-903`), three download landing pages and two preview pages (`text/html; charset=utf-8`, `:953-955`, `1086-1090`). The unit sends them today through `Output.Stream` with a `Content-Type` header, which works but is a streamed response: no `Content-Length`, and the stream deadline class rather than the plain one.

```go
type Output struct {
    // ...
    // Raw is a complete body sent as it is, with Content-Length. The handler sets
    // Header["Content-Type"]. Body and Stream are ignored when Raw is not nil.
    Raw []byte
}
```

Sparkle and browsers both accept chunked bodies, so this is not blocking. It matters for parity: Python sends `Content-Length`.

## 2. A reason on a served request

A handler can label a refusal (`apix.Error.Reason`) but not a success. This unit has served outcomes that must be countable apart from `ok`: the last-known-good release list was served (with its age), the page cap was reached, the policy store was unreadable and the default policy was served, the appcast had no item. Today the adapter counts them as its own events, outside the request metric.

```go
type Output struct {
    // ...
    // Reason labels a served request; "" means ReasonOK. It must be declared by the unit.
    Reason Reason
}
```

## 3. Confirm: `Auth: [firebase_user, none]` means "an account if one is proven, else anonymous"

`GET /v2/firmware/latest` is public, and reads the caller's account only to place it in a release's audience; an absent or unverifiable token is an anonymous caller, never a 401 (`backend/routers/firmware.py:462-494`). The unit declares `Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthNone}` and reads `call.Tenant()`.

This relies on: classes are tried in order; a class that refuses falls through to the next; `AuthNone` accepts every request with tenant `""`; and when Firebase is unreachable (`auth_unavailable`) the request also falls through to `none` rather than failing. If any of these is not the shell's behaviour, the route needs an `AuthOptional` wrapper or its own authenticator port. Test that pins the declaration: `TestTheNewestFirmwareCheckAcceptsAnAccountOrNoneAndReadsOnlyTheChannelHeader`.

At integration `ca5edc7eeac4`, `apitest.Handler` rejects the whole updates unit. The shell refuses
`AuthNone` alongside another mechanism and requires a deletion-gate policy when a tenant
class is declared. The optional-account declaration needs to address both checks.
