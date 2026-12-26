# Summary progress streams

`GET /v1/conversations/{conversation_id}/summary/stream` keeps its base64 JSON `done` payload with `structured` and `summary_covers_through`. Stored summaries can return just `done`. Live recap and native manual bindings retain their publication checks.

`POST /v1/conversations/{conversation_id}/reprocess/stream` uses the JSON reprocess route's authorization, rate limit, query parameters and writer claim. Validation and claim failures keep their HTTP status and detail. A pending transcript may return the ordinary HTTP 200 JSON projection. Once streaming starts, `error` carries JSON with `status_code` and `detail`. Success sends `done` with base64 JSON containing the full `conversation`. Disconnecting leaves the admitted run responsible for settling its claim and refunding retryable failures.

Both streams send a field name, a colon and space, the payload and a blank line. Text frames encode newlines as `__CRLF__`. A `: heartbeat` comment can appear during a wait. The `stage` field reports `reading` as generation starts, `writing` at the first preview and `finalizing` during save or response preparation. Omi notes may send one early `title` and completed Markdown sections as `data`. Protected titles suppress the preview. An explicit template sends raw Markdown deltas as `chunk`. Clients replace previews with the final result, which includes the usual speaker cleanup.

Route contract: [conversation lifecycle](../conversation-lifecycle.md#summary-progress-streams).
