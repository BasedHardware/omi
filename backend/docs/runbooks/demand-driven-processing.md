# Demand processing (retired rollout)

Production leaves demand scheduling off. Notes, memory extraction, vectors and task persistence
follow the eager path. Previously queued obligations still drain through the existing outbox.
The tool and surface gates stay disabled for compatibility with hosted MCP and client state
reports. The master switch and per-owner allowlist also gate those requests. There is no
percentage allocation or lazy scheduling switch.

`process_recent_conversations` is shared by app chat, Telegram/Linq's shared chat
core and hosted MCP. Its owner comes from authenticated/injected execution context,
never a tool argument. It promotes at most 20 indexed obligations from the last six
hours, once per 30 seconds per owner. Its response reports progress with
`ready=false`; no indexed debt is not proof that all historical work is complete.
A surface's closed-to-open edge wakes at most `OPEN_PROMOTE_LIMIT` (20) of the
newest indexed obligations from the last 48 hours; older debt keeps its tier and
its ceiling.
Redis indexes are not a historical discovery database. Existing durable recovery
continues to own unindexed or pre-rollout debt; no Firestore discovery scan was
added to surface or tool requests.
Desktop workers use their existing explicit production/development release
channel when `OMI_ENV_STAGE` is absent, preserving separate Redis namespaces.
