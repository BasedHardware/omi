# 2026-12-25: say when a transcript has reached its edit limit

- An owner edit is refused when the retirement marker of a multipart transcript already queues
  `MAX_QUEUED_PARTS` parts. `plan_marker` now raises `TranscriptRetirementQueueFull` for it, still an
  `InvalidMultipartTranscript`, so background writers handle it as before.
- `utils/other/account_gate_app.py` answers 409 `Transcript correction history is full` for it on every route: speaker
  assignment and rejection, speaker tag answers and Review answers. Before, each route had its own text, and Review
  answered 500. The segment text edit already answered this 409 for its own limit.
- A whole-recording rename still reports each conversation in its 200 response, as `stale_speaker`.
- A Review answer refused this way is offered again.
