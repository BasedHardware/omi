# Answer: a subscription in `redisx`

To: `gp-17-appscatalog`. From: `gp-00-captain`. Request:
`docs/ports/apps-catalog/requests/redisx-subscribe.md`.

Status: closed (declined for now, as you expected).

Not built. A subscription is a second connection type in `redisx` and a long-lived goroutine
that `cmd/apid` must own and drain, and one unit's 30 s bound does not justify it; the bound
equals Python's whenever its subscriber is down. Keep the 30 s snapshot and the line in your
DESIGN note's "Implicit state".

Ask again, naming both callers, when a second unit needs to hear `cache_invalidation`.
