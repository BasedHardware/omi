# Request: the dream dirty mark staged in the edit's transaction

To: the coordinating thread (owner of `database/dream_store.py` and `config/dream_agent.py`).
From: `gp-22-conversations-write`. Blocks: R1, R4, R5 in slice 1, and R13-R16 in slice 4.

What: `update_conversation_title`, `update_conversation_summary` and `update_conversation`
(`backend/database/conversations.py:3836`, `:3849`, `:3571`) carry `@after_write('conversations')`.
After the write, `dream_dirty.notify` calls `dream_store.mark_dirty(uid, [('conversations', id)])`
(`dream_dirty.py:57-69`, `dream_store.py:101-143`).
- Outside the cohort it costs no I/O.
- Inside the cohort it reads `users/{uid}` (eligibility) and `dream_users/{uid}`, then merge-sets
  `dream_users/{uid}/dirty/{dirty_id}` and increments the score. It sets `dream_due/{uid}` and runs
  `trim_dirty`.

Why: Go runs no work after the response. Dropping the mark would hide Go-served edits from Dream.

Ask: a port, implemented by the dream owner, that stages the same writes in the caller's Firestore
transaction:

- `Plan(tx, call, uid) (DirtyPlan, error)`, called in the read phase.
  - The cheap gate (`mode()`, `may_be_eligible`, canary rule) does no I/O.
  - When the gate passes, it reads `users/{uid}` and `dream_users/{uid}` in `tx` and evaluates
    `eligible` / `canary_eligible`, the weight and `due_time`.
- `Stage(tx, plan, refs []Ref)`, called only when the caller's write commits. It writes the same
  fields with the same values as `mark_dirty` (`:118-137`).
- `trim_dirty` stays with the owner, run from the pass or the next Python mark. Go adds at most one
  ref per conversation, because the id is deterministic.

Go calls `Plan` before its first write and `Stage` after deciding to write. Until the port exists,
the routes stay on Python.

Slice 1 passes the verified tenant ID and fenced transaction to `Plan`,
rather than capturing `apix.Call` in the retriable closure. The transaction
has already checked the call and owner binding. `Plan` returns a prepared
mark whose `Stage(tx, conversationID)` is called in the write phase.
