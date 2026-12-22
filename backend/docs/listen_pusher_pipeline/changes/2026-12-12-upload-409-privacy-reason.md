# Privacy reason on the upload 409 counter

`POST /v2/sync-local-files` answers every privacy refusal with the same HTTP 409 `sync_batch_privacy_blocked`, so `omi_sync_upload_responses_total` showed one series (`reason="sync_batch_privacy_blocked", branch="body_code"`) for all of them (#28256). The response built from a caught `BatchPrivacyBlocked` now carries a marker, and `branch` is the privacy reason: a `BatchPrivacyReason` value, or one of the five raise-site texts outside that enum listed in `utils/sync/admission_responses.py` (`recording_policy_changed`, `privacy_epoch_frozen`, `privacy_epoch_unavailable`, `shadow_artifact_owner`, `shadow_artifact_state`). Any other text is `unknown`. `reason` is unchanged, so existing queries on it still match.

The HTTP answer is unchanged: same status, body and headers. No contract, admission, privacy or custody behaviour changes, and no log line is added. A refusal built without a caught error keeps `branch="body_code"`.

Split the refusals with `sum by (branch) (rate(omi_sync_upload_responses_total{route="/v2/sync-local-files",status="409",reason="sync_batch_privacy_blocked"}[5m]))`. See `test_sync_upload_response_attribution.py`.
