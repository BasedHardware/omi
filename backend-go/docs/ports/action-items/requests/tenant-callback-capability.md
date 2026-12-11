# Request: a fenced write inside a tenant admission

To: the owners of `tools/archcheck` and `internal/queue`. From: `gp-16-actionitems`.

**What I wanted to write.** One admission around the whole write:

```go
s.queue.Tenant(ctx, tenant, func(scope *queue.Scope) error {
    job, _, _ := scope.Enqueue(ctx, initializing)
    err := s.docs.Fenced(ctx, call, tenant, apply)   // needs the request's apix.Call
    ...
    return scope.Activate(ctx, job.Key)
})
```

**Why it does not pass.** `tools/archcheck/escape.go` reports "capability may outlive its guard"
for any function literal that references an outer `apix.Call`, unless the literal is called on
the spot or is the callback of `queue.Scope.Subject`. `Store.Tenant` runs its callback
synchronously too, but the check does not know that, and a `Subject` callback nested inside the
`Tenant` callback is still inside a literal that references the call.

**What is built instead.** `actionitemstore.commit` admits the job in one `Tenant` call, runs
the fenced write outside it, and activates (or removes) the job in a second `Tenant` call. The
DESIGN note ("Durable effects") says what that changes: a queue erase no longer waits for the
write; the fence's deletion marker is what stops a write for an account being erased.

**Ask.** Either treat the callback of `(*queue.Store).Tenant` as synchronous in
`synchronousLiteral`, or give `Scope` a method that runs a function with the scope held and is
on that list. Then `commit` goes back to one admission; nothing else changes.
