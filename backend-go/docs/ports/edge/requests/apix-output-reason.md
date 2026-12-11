# Request: a successful response can carry a reason

To: `gp-01-apix`. From: `gp-12-edge`.

## What

`apix.Output` has `Status`, `Body`, `Header` and `Stream`. A handler can name a reason only on
an `*apix.Error`, so every 200 is counted as `ok`.

Two routes in this unit answer 200 in more than one state, and the difference is the alert:

| Route | States that are all `200` |
| --- | --- |
| `GET /v1/flags` | served; `flags_unconfigured`; `flags_unreadable`; `flags_stale` |
| `GET /v1/static-map` | `map_cache_hit`; `map_rendered` (one paid provider call) |

The DESIGN note's production numbers depend on them: paid renders per day is the count of
`map_rendered`, and `flags_stale` above zero is the outage alert.

## What the unit does today

The reasons are declared in `edge.Reasons()` and computed (`flagsReason` in
`internal/api/edge/handlers.go`, tested by
`TestFlagsAnswersNullVersionAndNoFlagsWhenTheSnapshotMayNotBeServed`), and then dropped,
because `Output` has nowhere to put them.

## What I am asking for

```go
type Output struct {
    // Reason labels a successful response; empty means ReasonOK. It must be in the unit's
    // Reasons.
    Reason Reason
    ...
}
```

The handlers then set it; no other change in this unit.
