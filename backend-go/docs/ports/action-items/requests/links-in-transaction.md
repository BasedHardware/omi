# Request: goal and workstream validation for tasks

To: the lanes that port goals and workstreams. From: `gp-16-actionitems`.

Python validates a task's `goal_id` and `workstream_id` twice:

1. in the router, before the write: `task_links.validate_task_links`
   (`backend/utils/task_intelligence/task_links.py:40-66`): the goal exists, the workstream
   exists, and the workstream's goal is the task's goal. A failure is 409 with the reason;
2. inside the create and update transactions, where a relationship conflict raises
   `TaskRelationshipConflictError` (409) (`backend/database/action_items.py`).

The unit declares one port, `actionitems.Links.Check(ctx, call, goalID, workstreamID)`, called
before the write for a task that names either. No adapter exists: goals and workstreams belong
to other units. `cmd/apid/mount_actionitems.go` fills the port with a stand-in that returns
`ErrLinksUnavailable`, so a task that names a goal or workstream is refused with 503 (reason
`links_unavailable`) rather than written unchecked. Tasks with neither are unaffected.

**Ask.** (a) An adapter for `Links` from the goals/workstreams lane. (b) A decision on the
in-transaction check: it needs a read of the goal and workstream documents inside
`actionitemstore`'s fenced transaction, which crosses unit ownership. Not ported here.

Test: `TestLinksAreValidatedBeforeAWriteAndOnlyWhenATaskHasOne`.
