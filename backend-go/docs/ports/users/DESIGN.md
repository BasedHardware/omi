DESIGN: Split the user router by custody and side effects, and stage the profile and settings port behind the account fence.

Python reference: `27e89f32a434a2118b38613f0d9fd05562c38cf1`. Integration base: `60954c42d393821a7bf3471965f700ca02a43523`. Production configuration and traffic were not read.

## Python behaviour being replaced

Auth labels describe the route entry point. Costs in the Slice 1 rows count Python business Firestore reads and writes (R/W), separate from authentication. Go adds one deletion-marker read to every fenced operation, plus a user read before existing-only writes if required. Literal route paths and citations come from the five named routers.

| Method | Path | Python | Auth | State and validation | Risk | Destination |
| --- | --- | --- | --- | --- | --- | --- |
| POST | `/v1/users/pendant-stop-feedback` | `backend/routers/users.py:351` | Firebase + rate limit | pendant_stop_feedback; existing user; strict reason, text and day range; 0R/1W | personal | profile/settings |
| GET | `/v1/users/profile` | `backend/routers/users.py:363` | Firebase | user document → profile projection; 1R/0W; empty → 410 | personal | profile/settings |
| POST | `/v1/users/account-deletion-wipes/run` | `backend/routers/users.py:375` | Internal task | Wipe or purge job state and tenant data | deletion | account deletion |
| POST | `/v1/conversations/deletion-batch-purges/run` | `backend/routers/users.py:487` | Internal task | Wipe or purge job state and tenant data | deletion | account deletion |
| PATCH | `/v1/users/geolocation` | `backend/routers/users.py:525` | Firebase | Redis users:{uid}:geolocation; coordinate validation and 4 decimal dedupe; 0R/0W, 1 Redis GET and at most 1 SET | custody | profile/settings |
| POST | `/v1/users/developer/webhook/{wtype}` | `backend/routers/users.py:567` | Firebase | Webhook config/state or outbound event | egress | user-content |
| GET | `/v1/users/developer/webhook/{wtype}` | `backend/routers/users.py:592` | Firebase | Webhook config/state or outbound event | egress | user-content |
| POST | `/v1/users/developer/webhook/{wtype}/disable` | `backend/routers/users.py:597` | Firebase | Webhook config/state or outbound event | egress | user-content |
| POST | `/v1/users/developer/webhook/{wtype}/enable` | `backend/routers/users.py:603` | Firebase | Webhook config/state or outbound event | egress | user-content |
| POST | `/v1/users/developer/button-event` | `backend/routers/users.py:618` | Firebase | Webhook config/state or outbound event | egress | user-content |
| GET | `/v1/users/developer/webhooks/status` | `backend/routers/users.py:632` | Firebase | Webhook config/state or outbound event | egress | user-content |
| POST | `/v1/users/store-recording-permission` | `backend/routers/users.py:664` | Firebase | store_recording_permission; GET missing → false, 1R/0W; POST bool query, existing user, 0R/1W plus authority projection when enabled | custody | profile/settings |
| GET | `/v1/users/store-recording-permission` | `backend/routers/users.py:670` | Firebase | store_recording_permission; GET missing → false, 1R/0W; POST bool query, existing user, 0R/1W plus authority projection when enabled | custody | profile/settings |
| DELETE | `/v1/users/store-recording-permission` | `backend/routers/users.py:675` | Firebase | Permission plus recording objects and references | deletion | recording lifecycle |
| GET | `/v1/users/onboarding` | `backend/routers/users.py:687` | Firebase | onboarding; GET missing → empty defaults, 1R plus admission reads/writes; PATCH only provided fields, 0R/0–1W | personal | profile/settings |
| PATCH | `/v1/users/onboarding` | `backend/routers/users.py:708` | Firebase | onboarding; GET missing → empty defaults, 1R plus admission reads/writes; PATCH only provided fields, 0R/0–1W | personal | profile/settings |
| POST | `/v1/users/private-cloud-sync` | `backend/routers/users.py:727` | Firebase | private_cloud_sync_enabled; GET missing → true, 1R/0W; POST bool query, authority transaction and conditional enrolment writes | custody | profile/settings |
| GET | `/v1/users/private-cloud-sync` | `backend/routers/users.py:733` | Firebase | private_cloud_sync_enabled; GET missing → true, 1R/0W; POST bool query, authority transaction and conditional enrolment writes | custody | profile/settings |
| POST | `/v1/users/people` | `backend/routers/users.py:744` | Firebase | People and speech sample metadata or objects | personal | user-content |
| GET | `/v1/users/people/{person_id}` | `backend/routers/users.py:766` | Firebase | People and speech sample metadata or objects | personal | user-content |
| GET | `/v1/users/people` | `backend/routers/users.py:786` | Firebase | People and speech sample metadata or objects | personal | user-content |
| PATCH | `/v1/users/people/{person_id}/name` | `backend/routers/users.py:810` | Firebase | People and speech sample metadata or objects | personal | user-content |
| DELETE | `/v1/users/people/{person_id}` | `backend/routers/users.py:821` | Firebase | People and speech sample metadata or objects | personal | user-content |
| DELETE | `/v1/users/people/{person_id}/speech-samples/{sample_index}` | `backend/routers/users.py:836` | Firebase | People and speech sample metadata or objects | personal | user-content |
| DELETE | `/v1/joan/{memory_id}/followup-question` | `backend/routers/users.py:882` | Firebase | Conversation follow-up state | personal | user-content |
| POST | `/v1/users/analytics/memory_summary` | `backend/routers/users.py:903` | Firebase | Feedback/rating or chat analytics | personal | user-content |
| GET | `/v1/users/analytics/memory_summary` | `backend/routers/users.py:917` | Firebase | Feedback/rating or chat analytics | personal | user-content |
| POST | `/v1/users/analytics/chat_message` | `backend/routers/users.py:930` | Firebase | Feedback/rating or chat analytics | personal | user-content |
| GET | `/v1/users/available-languages` | `backend/routers/users.py:1014` | Firebase | ordered language catalog; 0R/0W | personal | profile/settings |
| GET | `/v1/users/language` | `backend/routers/users.py:1020` | Firebase | language plus transcription_preferences.single_language_mode; GET nullable, 1R/0W; PATCH normalized supported code, 0R/2W and preferences invalidation | personal | profile/settings |
| PATCH | `/v1/users/language` | `backend/routers/users.py:1031` | Firebase | language plus transcription_preferences.single_language_mode; GET nullable, 1R/0W; PATCH normalized supported code, 0R/2W and preferences invalidation | personal | profile/settings |
| GET | `/v1/users/transcription-preferences` | `backend/routers/users.py:1061` | Firebase | language and transcription_preferences; GET default false/empty/null, 0–1R/0W; PATCH vocabulary ≤100 and optional mode, 0R/0–1W and local invalidation | personal | profile/settings |
| PATCH | `/v1/users/transcription-preferences` | `backend/routers/users.py:1068` | Firebase | language and transcription_preferences; GET default false/empty/null, 0–1R/0W; PATCH vocabulary ≤100 and optional mode, 0R/0–1W and local invalidation | personal | profile/settings |
| POST | `/v1/users/migration/requests` | `backend/routers/users.py:1090` | Firebase | Migration requests, protection level and content migration | custody | data protection migration |
| GET | `/v1/users/migration/requests` | `backend/routers/users.py:1135` | Firebase | Migration requests, protection level and content migration | custody | data protection migration |
| POST | `/v1/users/migration/batch-requests` | `backend/routers/users.py:1148` | Firebase | Migration requests, protection level and content migration | custody | data protection migration |
| POST | `/v1/users/migration/requests/data-protection-level/finalize` | `backend/routers/users.py:1183` | Firebase | Migration requests, protection level and content migration | custody | data protection migration |
| PUT | `/v1/users/preferences/app` | `backend/routers/users.py:1201` | Firebase | Redis user:{uid}:preferred_app; PUT validates app visibility, DELETE idempotent, 0W Firestore; catalog reads on non-default PUT | personal | profile/settings |
| DELETE | `/v1/users/preferences/app` | `backend/routers/users.py:1227` | Firebase | Redis user:{uid}:preferred_app; PUT validates app visibility, DELETE idempotent, 0W Firestore; catalog reads on non-default PUT | personal | profile/settings |
| GET | `/v1/users/training-data-opt-in` | `backend/routers/users.py:1244` | Firebase | training_data_opt_in; GET absent → false/null, 1R/0W; POST pending_review, timestamp, optional private-cloud-sync, notification; 0–1R/1+W | custody | profile/settings |
| POST | `/v1/users/training-data-opt-in` | `backend/routers/users.py:1253` | Firebase | training_data_opt_in; GET absent → false/null, 1R/0W; POST pending_review, timestamp, optional private-cloud-sync, notification; 0–1R/1+W | custody | profile/settings |
| GET | `/v1/users/location-context-consent` | `backend/routers/users.py:1270` | Firebase | location_context_consent; GET validates active expiry 1R/0W; PUT requires disclosure for grant, 0R/1W plus revoke Redis DEL | custody | profile/settings |
| PUT | `/v1/users/location-context-consent` | `backend/routers/users.py:1276` | Firebase | location_context_consent; GET validates active expiry 1R/0W; PUT requires disclosure for grant, 0R/1W plus revoke Redis DEL | custody | profile/settings |
| GET | `/v1/users/me/usage` | `backend/routers/users.py:1290` | Firebase | usage | billing | payments |
| POST | `/v1/users/me/byok-active` | `backend/routers/users.py:1324` | Firebase | byok-active | billing | payments |
| DELETE | `/v1/users/me/byok-active` | `backend/routers/users.py:1350` | Firebase | byok-active | billing | payments |
| GET | `/v1/users/me/subscription` | `backend/routers/users.py:1399` | Firebase | subscription | billing | payments |
| POST | `/v1/users/processing-backlog/process` | `backend/routers/users.py:1548` | Firebase | Waiting recordings and processing admission | custody | pipeline |
| GET | `/v1/users/me/usage-quota` | `backend/routers/users.py:1877` | Firebase | usage-quota | billing | payments |
| GET | `/v1/users/me/paywall` | `backend/routers/users.py:1947` | Firebase | paywall | billing | payments |
| GET | `/v1/users/me/trial` | `backend/routers/users.py:1957` | Firebase | trial | billing | payments |
| GET | `/v1/users/daily-summary-settings` | `backend/routers/users.py:1986` | Firebase | daily-summary-settings | delivery | devices/notifications |
| PATCH | `/v1/users/daily-summary-settings` | `backend/routers/users.py:2008` | Firebase | daily-summary-settings | delivery | devices/notifications |
| POST | `/v1/users/daily-summary-settings/test` | `backend/routers/users.py:2059` | Firebase | daily-summary-settings/test | delivery | devices/notifications |
| POST | `/v1/users/desktop-usage/daily` | `backend/routers/users.py:2260` | Firebase | Desktop daily usage | personal | user-content |
| GET | `/v1/users/daily-summaries` | `backend/routers/users.py:2294` | Firebase | Daily summary documents and share state | personal | user-content (Python until learning references refresh in Go) |
| POST | `/v1/users/daily-summaries` | `backend/routers/users.py:2312` | Firebase | Daily summary documents and share state | personal | Python generation |
| GET | `/v1/users/daily-summaries/search` | `backend/routers/users.py:2390` | Firebase | Daily summary documents and share state | personal | user-content (Python until learning references refresh in Go) |
| GET | `/v1/users/daily-summaries/{summary_id}` | `backend/routers/users.py:2414` | Firebase | Daily summary documents and share state | personal | user-content (Python until learning references refresh in Go) |
| PATCH | `/v1/users/daily-summaries/{summary_id}/visibility` | `backend/routers/users.py:2429` | Firebase | Daily summary documents and share state | personal | user-content |
| DELETE | `/v1/users/daily-summaries/{summary_id}` | `backend/routers/users.py:2447` | Firebase | Daily summary documents and share state | personal | user-content |
| POST | `/v1/users/daily-summaries/{summary_id}/regenerate` | `backend/routers/users.py:2465` | Firebase | Daily summary documents and share state | personal | Python generation |
| GET | `/v1/daily-summaries/{summary_id}/shared` | `backend/routers/users.py:2572` | Public share | Daily summary documents and share state | personal | user-content |
| GET | `/v1/users/mentor-notification-settings` | `backend/routers/users.py:2626` | Firebase | mentor-notification-settings | delivery | devices/notifications |
| PATCH | `/v1/users/mentor-notification-settings` | `backend/routers/users.py:2642` | Firebase | mentor-notification-settings | delivery | devices/notifications |
| GET | `/v1/users/me/llm-usage` | `backend/routers/users.py:2690` | Firebase | llm-usage | billing | payments |
| GET | `/v1/users/me/llm-usage/top-features` | `backend/routers/users.py:2710` | Firebase | llm-usage/top-features | billing | payments |
| GET | `/v1/users/export` | `backend/routers/users.py:2726` | Firebase | Tenant export across profile and content collections | custody | user-content |
| GET | `/v1/users/notification-settings` | `backend/routers/users.py:2778` | Firebase | notification-settings | delivery | devices/notifications |
| PATCH | `/v1/users/notification-settings` | `backend/routers/users.py:2783` | Firebase | notification-settings | delivery | devices/notifications |
| GET | `/v1/users/assistant-settings` | `backend/routers/users.py:2866` | Firebase | assistant_settings and update_channel; GET returns model defaults 1R/0W; PATCH typed section merge 1R/1W | personal | profile/settings |
| PATCH | `/v1/users/assistant-settings` | `backend/routers/users.py:2871` | Firebase | assistant_settings and update_channel; GET returns model defaults 1R/0W; PATCH typed section merge 1R/1W | personal | profile/settings |
| GET | `/v1/users/ai-profile` | `backend/routers/users.py:2902` | Firebase | ai_user_profile and generation inputs | personal | user-content |
| PATCH | `/v1/users/ai-profile` | `backend/routers/users.py:2910` | Firebase | ai_user_profile and generation inputs | personal | user-content |
| DELETE | `/v1/users/ai-profile` | `backend/routers/users.py:2924` | Firebase | ai_user_profile and generation inputs | personal | user-content |
| POST | `/v1/users/ai-profile/refresh` | `backend/routers/users.py:2940` | Firebase | ai_user_profile and generation inputs | personal | Python generation |
| POST | `/v1/users/ai-profile/synthesize` | `backend/routers/users.py:2972` | Firebase | ai_user_profile and generation inputs | personal | Python generation |
| POST | `/v1/users/me/llm-usage` | `backend/routers/users.py:3036` | Firebase | llm-usage | billing | payments |
| GET | `/v1/users/me/llm-usage/total` | `backend/routers/users.py:3054` | Firebase | llm-usage/total | billing | payments |
| POST | `/v1/users/client-state` | `backend/routers/users.py:3068` | Firebase + rate limit | expiring demand intent in Redis; strict surface/session/state validation; 0R/0W Firestore | personal | profile/settings |
| GET | `/v1/users/budget-choice` | `backend/routers/budget_choice.py:58` | Firebase + capability / rate limit | Period choice, allowance and cohort; capability and period checks | billing | payments / held content |
| PUT | `/v1/users/budget-choice` | `backend/routers/budget_choice.py:85` | Firebase + capability / rate limit | Period choice, allowance and cohort; capability and period checks | billing | payments / held content |
| POST | `/v1/users/fcm-token` | `backend/routers/notifications.py:35` | Firebase | FCM token and device metadata | delivery | devices/notifications |
| PUT | `/v1/users/time-zone` | `backend/routers/notifications.py:65` | Firebase | time_zone | delivery | devices/notifications |
| POST | `/v1/notification` | `backend/routers/notifications.py:83` | Service key | User push delivery | delivery | devices/notifications |
| POST | `/v1/integrations/notification` | `backend/routers/notifications.py:97` | Integration key | Integration push delivery | delivery | devices/notifications |
| PUT | `/v1/users/release-channel` | `backend/routers/dream_cohort.py:21` | Firebase | dream_release_channel and dream_app_build; strict channel/build; off → 404; 0R/1W | personal | profile/settings |
| GET | `/v1/dream/runs` | `backend/routers/dream_report.py:20` | Firebase | Dream run records | personal | Python generation |
| POST | `/v1/dream/runs` | `backend/routers/dream_report.py:46` | Firebase | Dream run admission and generation | personal | Python generation |

Inventory: 89 route decorators.

Later exclusive paths under `backend-go`: `internal/api/user-notifications`, `internal/adapters/usernotificationstore`, `cmd/apid/mount_user_notifications.go`, `cmd/parityd/unit_user_notifications.go`, `docs/ports/user-notifications`, and `parity/corpus/user-notifications`. User content uses `internal/api/user-content`, `internal/adapters/usercontentstore`, `cmd/apid/mount_user_content.go`, `cmd/parityd/unit_user_content.go`, `docs/ports/user-content`, and `parity/corpus/user-content`.

## Reads and Writes

Profile and settings use `users/{uid}`; Go fences that document against `account_deletions/{uid}`. Redis owns location and preferred app in the current Python design. The user document owns consent. Onboarding admission, private-sync authority, app visibility, notification delivery and demand intent need their owning contracts before cutover. Recording deletion owns object cleanup. Neither account-deletion task is in Slice 1.

## Cost per unit

Go's document-only GETs are one marker read and one user read. Document-only writes are one marker read and at most one user write, plus a user read when a response or existence check requires it. Static language catalog requires no business database call. No paid calls in the document-only subset. Use `omi_api_requests_total` and `omi_api_request_seconds` per route, alongside Firestore reads/writes per request and the capture owner's consent-to-enforcement latency distribution.

## Implicit state

- Recording permission defaults false and is read by capture-side privacy and upload decisions. Private-cloud sync has a legacy true default and is read by pipeline and authority consumers. New reads at the decision boundary must see committed changes; a session that previously read a grant needs a fresh check before retention. Coordination with capture owners is required before traffic.
- Training opt-in is a review request. It does not grant use of recordings. The request has a notification side effect and may enable private sync under separate consent. Python exposes no standalone training revocation in this inventory.
- Location disclosure uses an uncached Firestore authority and an expiring grant. Redis holds location, not authorization. Lost cache deletion must leave disclosure blocked and the location may remain stored until its Redis expiry.
- Transcription uses a Python optional Redis projection and explicit invalidation. Go reads primary state each time. Language changes the preferred code and the single-language mode together. Existing Python readers may still serve their Redis projection until expiry.
- Python onboarding GET issues a short-lived backend admission. Keep that route on Python until the listen owner supplies a compatible admission port. A read of the settings alone cannot substitute for issuance.
- Profile output needs an explicit client-field projection and contract review before cutover. Retain nullable documented values on older documents.
- Rejecting unsupported cross-unit operations leaves their side effects with the Python owner. No goroutine may inherit a request capability.

## Crash and race table

| Interleaving | Durable state and recovery |
| --- | --- |
| Firestore commit before Redis cleanup | Firestore revocation authorizes no further disclosure. Retry cleanup idempotently. Redis retention remains bounded by key TTL. |
| Two devices modify different settings | Merge submitted field paths only. For language write both coupled fields atomically. |
| Consent revoked during live capture | The next custody boundary must reread or compare the authoritative consent version. Existing buffers remain under capture ownership until that decision. |
| User document absent | GET returns the route default or 410. Only routes with Python upsert semantics can create a partial document. Transaction retries must converge on the same owner path. |
| Owner deletion starts mid-write | Transaction reads the marker before tenant I/O. Marker conflict retries against the latest state and refuses the write. |
| Audio reads during write | Reader sees one committed document version. Python Redis transcription projection can be older; it is outside this lane. |

## Departures from Python

- D1. Every Go document write is fenced. Oracle case `users-recording-write-deleting`.
- USERS-ATOMIC-LANGUAGE. Python `users.py:1031` writes language and mode separately. Go must commit them together. Oracle case `users-language-write`.
- USERS-PROFILE-PROJECTION. Python `users.py:245,363` permits document extensions. Go includes the legacy onboarding map and keeps an explicit projection for the rest of the document. The user document also carries unrelated entitlement and privacy fields. Oracle case `users-profile-old-shape` verifies the onboarding wire shape.

## Decision

Use typed setting ports and a Firestore adapter with field-specific writes. A generic user-document API would couple clients to internal field layout and make it harder to enforce per-route mutations. Retain Python operations with unresolved dependencies intact until their owners supply ports. The two account-deletion task targets, recording deletion, data migration, and generation are outside the slice. No dead route removal is justified by this inventory.

ETA: 8 hours for the document slice and initial emulator oracle. The remaining cross-unit contracts need owner estimates.

### Draft boundary and cache retention

The parity binary mounts 18 operations. Pass 3 adds assistant settings GET
and PATCH, pendant stop feedback POST, geolocation PATCH, and preferred app
DELETE. The captain owns generated apid registration.

Assistant PATCH merges sections in a fenced transaction. Pendant feedback
replaces the note on an existing profile and keeps the Python rate policy.
Geolocation retains the shared 30-minute Redis TTL and validates coordinates
before caching. Preferred app DELETE removes the owner’s Redis key
idempotently.

The remaining profile/settings operations stay with their dependency owners.

| Operation | Required contract |
| --- | --- |
| GET onboarding | Listen admission issuance |
| POST private cloud sync | Atomic privacy authority write and enrolment |
| PUT preferred app | App catalog visibility |
| POST training opt-in | Review notification dispatch and private sync |
| POST client state | Expiring demand intent |
| PUT release channel | Dream release gate |

Budget choice and recording deletion stay with payments and recording
lifecycle, respectively.

Language and transcription caches are optional shared Redis projections
(`backend/database/firestore_cache.py:39–77`), keyed
`fs:v{global}:{namespace}:v1:b64:{encodedUid}`. Nominal TTLs are 300s and
120s respectively, each with up to 10% jitter. Go invalidates matching keys
after the commit and reads Firestore directly. A lost invalidation can affect
Python readers until TTL expiry. Location Redis retention is 30 minutes
(`backend/database/redis_db.py:532–559`); location consent authorization
uses Firestore.

Policy first stated in Go for profile GET, language GET/PATCH, transcription
preferences GET/PATCH, recording permission GET/POST, private sync GET,
onboarding PATCH and training opt-in GET. Available languages and location
consent follow their manifest's Firebase policy.

The fenced write may rotate a batch privacy version in the same transaction
when required by docstore. That adds a Firestore write beyond the business
document. A retry rereads the deletion marker before preparing a new version.

Reader anchors: listen's private-sync checks are in
`backend/routers/listen/runtime.py:706,1084`; the Go projection reader is
`internal/adapters/pushdsettings`. Interactive chat reads location consent
in `backend/utils/retrieval/agentic.py:829`. The Go capture reader in
`internal/adapters/sessionprivacy` reads a fresh fenced privacy snapshot.

## Read-only admission and cost

Language and transcription preference GETs require explicit cache approval under MountReadOnly because the Python reader can populate Redis. The Go adapter reads the authenticated tenant directly.

## Optional named tasks

The unbound TaskDispatcher port accepts a stable task ID, JSON bytes and optional
schedule. Queue, target and OIDC identity come from configuration. After a lost
receipt, retry the same name within Cloud Tasks' deduplication window. A confirmed
duplicate reports no new creation. The worker still needs idempotent processing.
