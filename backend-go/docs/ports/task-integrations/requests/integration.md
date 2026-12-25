# Request: registration, routing and parity inputs for `task-integrations`

To: `gp-00-captain`. From: `gp-38-tasks-ecosystem`. Status: open.

1. **Gating.** Slice 1 (routes 1–8 in DESIGN §1) may mount once G1–G3 are ported or proven off in production. Slice 2 (routes 9–22) stays unmounted until SCA-8351 has a recorded disposition for every item. Record both gates in the README table "Routes that wait on something nobody has ported".
2. **Registration.** Register only the eight staged Slice 1 routes as described in [the Slice 1 handoff](slice-1-staging.md). Later route registration follows its separate gate. `GET /v1/what-matters-now` and `POST /v1/what-matters-now/evaluate` stay routed to Python.
3. **Callback precedence.** `/v2/integrations/{todoist,asana,google-tasks,clickup}/callback` and `/v2/integrations/{app_key}/callback` (`backend/routers/integrations.py:657`) must move to Go together, or stay in Python together. Python resolves the overlap by mount order (`backend/app_roles.py:215-216`).
4. **Policy.** Accept the Go-stated policy for the 16 `ti` routes on `route_policy_legacy_missing_routes.txt`: `AuthFirebaseUser` for 1–2 and 9–18, `AuthNone` (public HTML) for 19–22, and data domain `task_integrations`.
5. **Departures needing a ruling.**
   - Route 15 caps Asana pagination at 100 pages, with 502 past the cap (Python has no cap).
   - Route 13 writes a `users/{uid}/task_integration_exports/*` receipt when `Idempotency-Key` is present. This is a new subcollection. It is covered by live enumeration in `backend/database/user_data_deletion.py:149-160`.
   - Route 11 drops the dead default re-read.
   - Legacy `str(dict)` OAuth state is no longer parsed.
   - An `app_key` containing `/`, or equal to `.` or `..`, returns 400 from `docstore.Doc`; Python fails with a 500.
6. **Device binding.** Routes 3, 7 and 8 need `resolve_client_device_from_request` (`backend/routers/task_recommendations.py:104-124`). `internal/adapters/telemetrystore/device.go` and `internal/api/usernotifications` each parse the headers. Name one shared resolver this unit may take through `cmd` wiring.
7. **Parity corpus.** Slice 2 cases need a provider fake (Todoist, Asana, Google Tasks, ClickUp, and the token endpoints) in the harness. The recorder must redact `access_token`, `refresh_token`, `code`, `client_secret` and `state` from requests and responses.
8. **Python-owner question.** In `backend/templates/oauth_callback.html:74`, `redirect_url` is HTML-escaped inside a JS string, so the deep link the script navigates to for asana and clickup contains `&amp;requires_setup=true`. Go reproduces Python's bytes. Should Python change, and with it the Go contract?
