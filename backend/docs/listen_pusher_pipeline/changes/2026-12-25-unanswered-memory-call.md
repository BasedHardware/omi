# An unanswered memory call stays owed

A provider outage used to read as "nothing to remember", so that conversation's memories were never made. Now
`utils/conversations/lazy_enrichment.py` keeps the settled row open for its memories only, on the lazy and the eager
path. The outbox row is re-armed; there is no new queue, job or flag.

**Limit.** One conversation causes at most **8** paid memory calls for the same words, over about 19 hours, and at
most **40** in its whole life. The call is written down before it is made, so a crash, a second worker or an edit
cannot hide a call or bring the next one forward. After the limit the state is `given_up`, not `done`, and one
`omi_fallback_event` with `outcome=exhausted` is sent. New words start a new count of 8, within the 40.

**State on the conversation row.**

- `demand_memories`: `{source, state, attempts, calls, retry_at}`, state `owed`, `done` or `given_up`. `source` is the
  hash of what the extractor reads, so a task or title edit makes no paid call.
- `demand_enrichment_steps`: the input each of `apps`, `tasks` and `vector` last finished. A retry runs only what is
  missing.
- `demand_enrichment_applied_hash` is written only when nothing is owed.

Each write is a transaction that checks the account, the deletion tombstone, `sync_content_revision` and the owner
epoch (`update_demand_enrichment`). If the conversation changed, nothing is written and the wake comes back in two
minutes. These fields do not rebuild Home.

The v3 memory stage keeps its own limit of 5 tries per settled summary.
