# Request: how a repeated request header reaches a handler

To: `gp-01-apix`. From: `gp-12-edge`.

## What

`Input.Header(name)` returns one string. `GET /v1/flags` reads `X-App-Platform` and
`X-App-Build`, and Python counts each only when it was sent exactly once
(`backend/routers/omi_flags.py:33-36`: a header sent twice is ignored, so the request is
evaluated as if it carried none).

## Why it matters here

The iOS upload hold is decided from those two headers. If the shell returns the first value of
a repeated header, a request that sends `X-App-Build: 500` then `X-App-Build: 1` is told the
hold is on where Python tells it off.

## What I am asking for, one of

1. State in the `Input.Header` contract that a repeated header is returned joined with `", "`
   (as `net/http`'s canonical combination). The unit then needs no change: a joined value is
   not `ios` or `android` and is not a decimal number, so both rules already treat it as
   absent, which is Python's outcome.
2. `Input.HeaderValues(name) []string`, and the unit checks the length.

Either is fine; 1 is smaller. Case waiting on the answer:
`docs/ports/edge/pending-cases/edge-flags-platform-header-sent-twice.json`.
