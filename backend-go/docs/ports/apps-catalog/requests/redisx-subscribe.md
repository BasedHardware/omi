# Request (optional): a subscription in `redisx`

To: `gp-00-captain`. From: `gp-17-appscatalog`. Not blocking; nothing waits on it.

**What.** A way for an adapter to learn that a channel received a message, for example

```go
// Subscribe delivers each message published on channel until ctx ends. It reconnects, and
// reports each gap so the caller can treat everything it remembers as stale.
func (c *Client) Subscribe(ctx context.Context, channel string, each func(payload string), gap func()) error
```

**Why.** When a write changes the public catalog, Python deletes the shared Redis key and
publishes the key name on `cache_invalidation` (`backend/utils/apps.py:363-377`,
`backend/database/redis_pubsub.py`); its instances drop their process copy about a second
later. Go does not hear the publish, so a removed or newly private app can stay listed for
the snapshot's 30 s (DESIGN.md "Implicit state"). With a subscription the adapter would drop
its snapshot on the message and the bound becomes about a second, as in Python.

**Why it can wait.** 30 s is also Python's bound whenever its subscriber is down, and detail
is never served from the snapshot. A subscription needs a second connection type and a
long-lived goroutine owned by the binary, which is a bigger change to `redisx` and `cmd/apid`
than this unit justifies alone.
