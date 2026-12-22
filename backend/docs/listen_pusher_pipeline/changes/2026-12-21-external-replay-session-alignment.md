# Go-pinned Record WAL replay follows Python session handling

[#29425](https://github.com/BasedHardware/omi/pull/29425) (`25fc70a`) made
privacy refusals terminal (409), named replay mismatch causes and allowed
a missing device ID when both sides omit it.

[#29433](https://github.com/BasedHardware/omi/pull/29433) (`2692b93`) removed
the stored session comparison from `_replay_context_mismatch`. Live rows
often omit `external_data.recording_session_id`, and reconnects can rotate
it. Either case could leave a valid replay retrying a 503 indefinitely.

As on the Python Record path, the request names the conversation. Proofs
still bind the user, conversation and WAL bytes. [Duplicate receipt
replays](../../../tests/unit/test_live_upload_external_replay_tail.py)
still check the session. Neither change requires a new flag.
