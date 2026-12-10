# Request: a response body that is bytes

To: `gp-01-apix`. From: `gp-12-edge`.

## What

`apix.Output.Body` is encoded as JSON. Two routes in this unit answer with bytes that are not
JSON: `GET /v1/static-map` (`image/png`, at most a few hundred kilobytes, already in memory
because it was just read from the cache or drawn) and `GET /metrics` (Prometheus text).

## What the unit does today

`raw()` in `internal/api/edge/wire.go` sets `Content-Type` and writes the bytes through
`Output.Stream` in one `Write`. That works, but it tells the shell the response is a stream:
no `Content-Length`, and whatever the shell does for streams (flush behaviour, the stream
timeout class, no body in an error after the first byte) applies to a response that is
complete before the first byte is sent.

## What I am asking for

```go
type Output struct {
    // Raw is a complete body that is not JSON. The handler sets Content-Type in Header.
    // At most one of Body, Raw and Stream is set.
    Raw []byte
    ...
}
```

with `Content-Length` set by the shell. `raw()` then becomes one line and the two handlers do
not change.
