# Go session admission failures (SCA-9477)

Count `event=go_session_submit outcome=error` by reason and serving revision over the same 15 minutes as `omi_batch_rollout_intake_total{engine="go"}`. The error counter covers exceptions around a logical submit. Each warning describes that same failed attempt. The wider batch intake retry log also includes decode and preparation failures. Never add these counts or interpret them as distinct uploads.

Compare edge ok (validated accepted or cache-hit receipts) to `omi_go_batch_intake_total` separately. Workerd counts requests, including staged parts. It excludes early validation, deletion and policy refusals from service errors. A transport failure or lost receipt leaves admission uncertain. The caller keeps the same retry and custody rules. No flags or wire changes. Revert the change to remove the diagnostic. See `tests/unit/test_batch_go_engine.py`.

Keep `event=go_session_admission` separate. It describes workerd rejection tags and transport or validation details, including events outside the submit counter. A 410 tagged `deleted` or `privacy` follows the privacy fence without a submit error. Missing or unknown 410 tags leave custody uncertain and produce one retryable `gone` submit error. An interrupted HTTP 200 body is a timeout or transport failure. A complete but unreadable receipt is a receipt body failure.
