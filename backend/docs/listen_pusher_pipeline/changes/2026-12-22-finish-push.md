# summary/wait can answer with one stream

`GET /v1/conversations/{id}/summary/wait` answers a client that sends `Accept: text/event-stream` with one stream
instead of one step per request (`backend/utils/conversations/v3/finish_push.py`). It sends the conversation when the
builder commits it with its title, and again when its summary is stored. JSON clients are unchanged, and no released
client asks for the stream.

`OMI_FINISH_PUSH` (default on) turns it off. The path still needs experiment `fast_end_feedback`. It adds no publisher,
no stored field and no write. `summary_wake.subscription` is the wait's own subscription, moved out so both use it.

Events, limits, the measured budget and the relation to #28811 are in the
[Finish to Home budget](../../architecture/2026-12-22-finish-to-home-5s-physics-budget.md).
