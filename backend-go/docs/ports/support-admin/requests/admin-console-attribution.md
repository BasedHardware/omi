# Request: admin.omi.me sends operator attribution on every admin call

From lane `gp-40-support-admin`, 2026-12-11. For: the admin.omi.me owner (web), via the captain.

The Go routes refuse an admin-key request without `X-Admin-User` (SA-D3). Routes that return user content also require a verified actor (C3). The Go routes take no traffic until admin.omi.me sends all of the following server-side:

| Header | Value | Routes |
| --- | --- | --- |
| `X-Admin-User` | the signed-in admin's Firebase uid | every `/v1/admin/fair-use/*`, `/v1/admin/feedback/*`, `/v1/admin/device-diagnostics/*`, `/v1/admin/chunk-diagnostics/*` call. Python's fair-use handlers ignore it today (`backend/routers/fair_use_admin.py:112-119`), so the console may not send it there yet |
| `X-Admin-Assertion` | that admin's current Firebase ID token, forwarded unchanged | content routes: fair-use user detail and case lookup, feedback event context, device diagnostics bundle, chunk diagnostics lookup |
| `X-Support-Ticket`, `X-Support-Reason` | the ticket or case id and a one-line reason, ≤128 and ≤300 characters, percent-encoded UTF-8 | every route that names a uid, case, event or ticket |

Please confirm which of these the console sends today, and give a date for the rest. Python ignores headers it does not read, so the console can send them before cutover.

The nightly Cloud Scheduler job that calls `POST /v1/admin/feedback/reports/generate-yesterday` with the admin key needs the same treatment. Its preferred fix is `requests/captain.md` §3, which moves it to an OIDC identity.
