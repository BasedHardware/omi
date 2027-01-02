# Recording speaker endpoints share the global marker-error response

`backend/routers/recording_speakers.py` drops its route-local `ConversationMarkersUnavailable` handler and delegates to the centralized typed error map in `account_gate_app.py`.

The status code (HTTP 503) and JSON body remain unchanged; responses now also include `Retry-After: 2`, matching the other routes governed by the shared boundary. No feature flag or rollout step is required — the change activates on deploy.

Verified by `backend/tests/unit/test_recording_speakers.py` and `backend/tests/unit/test_account_gate_app.py` (140 tests passed) plus `omi-panel` `review-20270102t004343-95a2` (`SHIP`).
