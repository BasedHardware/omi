# Request: correct three things the route manifest says about this unit's routes

To: `gp-00-captain` (who routes it to the manifest's owner). From: `gp-12-edge`.

`backend/route_policy_manifest.yaml` disagrees with the serving Python on these routes. Go
follows the code, so `apitest.CheckPolicies` will report each row until the manifest changes.

| Routes | Manifest | Python | Go |
| --- | --- | --- | --- |
| `POST /v1/jit/trigger-feedback`, `POST /v3/memories/{memory_id}/use` | rate limit `memories:modify` | no limiter: the handlers declare only the user dependency (`backend/routers/retired_app_client_contracts.py:75,102`) | none |
| `POST /v1/jit/proactivity/reservations` | rate limit `agent:execute_tool` | none (`:88`) | none |
| `GET /v1/frame-requests/temporary/{request_id}/image` | rate limit `frame_requests:read` | none (`:112`) | none |
| all eight retired routes | auth `firebase_id_token` only | the shared user dependency, which also accepts the admin-key form (`backend/utils/other/endpoints.py:157`) | `AuthFirebaseUser`, `AuthAdminKeyUID` |
| `GET /v1/jit/rollout-decision` | `data_domain: unknown` | no data is read or returned | `DomainUserProfile`: `apix` has no "unknown" domain |

Why Go does not add the limits: the 410 is the whole contract of a retired route. A limiter
would add a 429 that no released client has ever been sent by these paths.

Asked for: the manifest rows changed to match, or a ruling that the retired routes should be
limited in both runtimes (then Python changes first and the corpus is re-recorded).
