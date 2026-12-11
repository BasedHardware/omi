# Workstreams composition requests

- Confirm the route split with U-13. The list and summary handlers call the same screen-activity store (`backend/routers/focus_sessions.py:128-171`). Keep both on the Python path until the screen-frames owner takes them.
- Keep POST retry and retry-all on the Python path. Preserve the authentication and idempotency headers across routing (`backend/routers/pending_work.py:131-188,201-216`).
- Provide action-item reads for the workstream detail projection and coordinate the work-intent and import task writes with the action-item owner (`backend/database/workstreams.py:585-619,1236-1648`). Workstreams owns its consumer port. Task mutations and their effects need a compatible transaction boundary.
- Confirm ownership of the derived association-index refresh (`backend/routers/workstreams.py:75-82,113-121`) and sync-job projection (`backend/routers/pending_work.py:43-54`).
- Register the unit, its rule IDs and Python sources in the parity registry after the adapter exists. Confirm the provisional corpus rule IDs against that registration.

## Staged implementation handoff

- Action-item owner. Expose the workstream task projection and a transaction-compatible mutation boundary for task attachment and goal-link import. The existing public task writer starts its own transaction and enqueues task effects, so a call from a workstream transaction would split the commit. Coordinate cache invalidation and task effects with that owner.
- Association-index owner. Supply the refresh adapter for workstream PATCH and intent resolution. The PATCH handler invokes this port on fresh writes and receipt replay when provided. Keep PATCH off the traffic map until the adapter is wired.
- Home and sync owners. Supply the pending conversation classifier and owner-indexed sync projection. The combined endpoint needs the same Home cutoff, ownership cohort and recording deduplication as Python.
- Captain. Keep the shared registry and serving route map disabled for this partial draft. Register the complete unit and record the corpus after the outstanding composition routes are implemented.
