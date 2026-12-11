# Request: developer-app notification dispatch

To: `gp-29-user-notifications`. From: `gp-36-integrations`.

`POST /v2/integrations/{app_id}/notification` (`backend/routers/integration.py:527-576`) builds
`NotificationIntent.app_integration(user_id, app_name, app_id, message, source='api.v2.integration',
policy=EXTERNAL_APP_HOURLY)` and calls `dispatch_notification`. It answers 429 with the
rate-limit headers when the outcome is `SUPPRESSED`, otherwise 200 with the same headers.

Asked for: a port `DispatchAppNotification(ctx, intent) (Outcome{Status, RateLimitHeaders}, error)`
with the same policy and limit (`APP_NOTIFICATION_LIMIT`). Python keeps
`POST /v1/integrations/notification` in your unit; this is the v2 developer route only.
