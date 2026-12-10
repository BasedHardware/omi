# Request: a reader for the `maintenance_notice` flag-store rule

From lane `gp-13-updates`, 2026-12-10. For: `gp-00-captain` (or the lane that ports the flag store).

## What

`GET /v2/desktop/update-policy` overlays the maintenance notice on the macOS policy (`backend/routers/updates.py:1202`, `backend/utils/maintenance_notice.py:190-195`). The notice is the payload of the flag-store rule `maintenance_notice`, read through the flag store's process cache, not from the customer database. The unit declares

```go
type Notices interface {
    // Current returns the notice now configured, or nil.
    Current(ctx context.Context, call apix.Call) *rules.Notice
}
```

and parses a payload with `rules.ParseNotice(payload string) (rules.Notice, bool)`. Nothing implements `Notices`: there is no Go reader of the flag store on `origin/main` or `origin/go-port/integration`.

## Wanted

One shared reader, owned by whoever ports the flag store, with a method this unit's adapter can call:

```go
// Payload returns the raw payload of a flag-store rule and whether the rule is on.
// A store that cannot be read returns ok false and an error; the caller decides.
func (f *Flags) Payload(ctx context.Context, live interface{ Err() error }, rule string) (payload string, ok bool, err error)
```

## Until then

The policy route is built and tested with a notice set by the test. In a deployment without this reader the route would serve the policy with no overlay, which is Python's behaviour when the rule is off.
