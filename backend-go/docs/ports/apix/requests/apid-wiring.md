# Request: construct the gate and the limiter in `cmd/apid`

To: `gp-00-captain`. From: `gp-01-apix`.

`cmd/apid/main.go` on `go-port/integration` passes a nil gate and a nil limiter to `apix.New`
with a note that the adapters are not on the branch yet. They are on `lane/gp-01-apix` now.
`cmd/apid` is not this lane's, so this is the wiring as a request.

```go
gate, err := apigate.New(docs, cfg.gateReadTimeout) // *docstore.Store; a positive bound, 5 s suggested
if err != nil {
    return err
}
limiter, err := apiratelimit.New(redis, apiratelimit.Config{
    Boost:       cfg.rateBoost,        // RATE_LIMIT_BOOST, default 1; zero is refused
    BoostExempt: cfg.rateBoostExempt,  // RATE_LIMIT_BOOST_EXEMPT; apiratelimit.DefaultBoostExempt() when unset
    Shadow:      cfg.rateShadow,       // RATE_LIMIT_SHADOW_MODE == "true"
})
if err != nil {
    return err
}
server, err := apix.New(cfg.shell, auth, gate, limiter, registry, b.Clock, b.Log)
// ...
if err := server.AddReadiness("firestore", gate.Ready); err != nil { return err }
if err := server.AddReadiness("redis", limiter.Ready); err != nil { return err }
```

Four things to decide there, none of them the shell's:

0. **The gate's read timeout.** The Firestore client retries an unreachable backend until its
   context ends. Without the adapter's own bound a request waits out its whole route deadline
   (two minutes by default) and answers 504; with it the answer is the retryable 503 Python
   gives. `apigate.New` refuses zero.
1. **The three limiter knobs are new keys for `config.go`.** Python reads them at import
   (`backend/utils/rate_limit_config.py:47-48,85`). The boost-exempt default is a list in that
   file (`_BOOST_EXEMPT_DEFAULT`); Go needs the same list or the same environment value.
2. **`apix.Config.TrustedProxyHops`** decides which address an IP-keyed limit counts by. Zero
   uses the connection's address, which behind a load balancer is the balancer. The value is
   the number of proxies that append to `X-Forwarded-For` in front of `apid`.
3. **`apix.Config.LogSalt`** keys the tenant hash in the request line. It is not a credential
   the shell checks, but two replicas need the same value for one tenant's lines to correlate.

`cmd/apid/auth_test.go` compares `principal.Class` with `""`. That compiles: `AuthClass` is a
string type, as in the first stubs.
