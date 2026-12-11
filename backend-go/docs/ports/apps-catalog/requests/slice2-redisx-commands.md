# Request: typed `redisx` commands for set transitions, counters, a script and a publish

To: `gp-00-captain` (`internal/platform/redisx`). From: `gp-17-appscatalog` (Slice 2a).

**What.**

```go
func (c *Client) SAdd(ctx context.Context, key string, members ...string) (added int64, err error)
func (c *Client) SRem(ctx context.Context, key string, members ...string) (removed int64, err error)
func (c *Client) Decr(ctx context.Context, key string) (int64, error)
// EvalScript runs a script registered once per client by its source (EVALSHA, falling back
// to EVAL on NOSCRIPT) and returns its integer reply.
func (c *Client) EvalScript(ctx context.Context, script *Script, keys []string, args ...string) (int64, error)
func (c *Client) Publish(ctx context.Context, channel, message string) (receivers int64, err error)
```

**Why.**

| Command | Python key or channel | Python lines | Go use |
| --- | --- | --- | --- |
| `SAdd`, `SRem` | `users:{uid}:enabled_plugins` | `backend/database/redis_db.py:373-379` | enable and disable move the install counter only when the reply reports a change |
| `Decr` | `plugins:{id}:installs` | `:426-428` | disable |
| `EvalScript` | `plugins:{id}:reviews` | Python's own Lua merge, `:316-337` | the field-scoped review merge (DESIGN-SLICE-2 departure R1) |
| `Publish` | `cache_invalidation` | `backend/utils/apps.py:363-377`, `:611-619`; `backend/database/redis_pubsub.py` | after a Go write invalidates the catalog, Python instances drop their 30 s process copy within about 1 s |

If units may call `Client.Do`, say so: then only `EvalScript` (for NOSCRIPT handling) is needed, and the rest are thin wrappers in the adapter.

**Not asked for.** A subscription ([redisx-subscribe.md](redisx-subscribe.md) stays optional).
