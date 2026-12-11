# Request (2b, not blocking 2a): hand steps that stay in Python to Python

To: `gp-00-captain`. From: `gp-17-appscatalog`.

**What.** A durable queue a Go route can enqueue to and a Python worker consumes, idempotent by key.

**Why.** `POST /v1/apps/migrate-owner` (`backend/routers/apps.py:2023-2068`) starts two background steps after the ownership move:

- `migrate_memories(old_id, uid)` (`:2065`);
- `update_omi_persona_connected_accounts(uid)` (`:2066`, `:2071-2095`). This step calls `generate_persona_prompt` and `generate_persona_desc`, which stay in Python.

A Go port of the route enqueues both with the key `(old_id, new_id)` after the last ownership commit (DESIGN-SLICE-2 invariant I3).

**Until it lands.** Route 13 stays on Python. Nothing in Slice 2a needs this.
