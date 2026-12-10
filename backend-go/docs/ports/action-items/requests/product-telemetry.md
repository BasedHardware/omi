# Request: a home for the `Task Assignee Corrected` product event

To: `gp-00-captain`. From: `gp-16-actionitems`.

Python's update route emits a product-telemetry event when a client changes a task's owner
(`backend/routers/action_items.py:806-824`): `Task Assignee Corrected` with the item id, its
conversation id, the previous and the new assignee.

It is not ported. The event needs the owner the row had *before* the write. The effects job is
state-derived (it reads the row after the write), so it cannot recover the previous owner, and
the request does nothing after its response. Two ways to carry it, neither this lane's to choose:

- the effects job's meta gains `previous_owner` (a closed three-value field, not task content), or
- product telemetry gets a port of its own with an outbox.

Until one is chosen, a Go-served update changes the owner and emits no event. This is listed
under "Not done" in the lane report; it is not in the subtract list.
