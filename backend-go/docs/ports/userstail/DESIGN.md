# userstail

Only GET `/v1/users/me/subscription` and POST `/v1/users/processing-backlog/process` bind in the local full-mode `apid` allowlist. Both require the existing emulator gate and a migrated session database at `APID_DATABASE_URL`. The desktop deployment and read-only inventory admit neither route. Other tail routes remain dark. Python references below are relative to backend/routers at e3483f333da3.

## Session audio

The full-mode proof covers the session billing projection only. It cannot replace the production billing catalog, Stripe reconciliation or accounting for non-session usage. Before traffic, connect the account authority for new-free eligibility and reconcile usage across engines. A missing introductory grant never infers that an existing account is new from its first Go upload.

Admission reads the server plan in a fenced tenant snapshot. An unexpired paid subscription can process immediately. An explicit `new_free_transcription_grant` on the owner document permits up to 18,000 seconds once per account. Ordinary free audio waits for a choice. The grant producer and Pro/on-device UI are outside this Go port. BYOK stays outside the platform allowance.

The owner lock serializes duration reservations and explicit choices. Migration 011 keeps monthly totals and hashed request receipts under `owner_usage`. Deleting a conversation cannot refund the introductory grant or revive a request key. Owner erasure cascades to the reservations. Held chunks have no scheduled wake. Existing deadline receipts stay held. A UTC month change replenishes the 18,000-second free budget for a future tap only. GET never releases audio. POST releases whole funded chunks newest first, stamps the request digest, and preserves the tenant entitlement, privacy and deletion fences. A replay of a successful choice cannot include later uploads. Held totals group distinct chunks by session before limiting the recording page to twenty.

The two custody gauges use indexed Postgres reads. Paid status uses the unexpired subscription term observed at admission or release. The missing-conversation count includes retained failed audio. A scrape fails if it exceeds two seconds or either query exceeds 100,000 candidates (old active chunks or unlinked sessions). No owner IDs are exported.

## Route ledger and duplicate check

Read the decorators with Python AST, including the account router prefix. Compared verb and full template to the Go registrations from git show on origin/lane/cloud-w6-bundle-d4-batch3-and-4 (127e30db84), origin/main (a9917525c4) and the pinned base. Expanded root, prefix and webhook constants in usercontent and usernotifications and included route helper literals. Of 84 routes, 53 belong to existing units, seven are excluded, and the following 24 have zero method and path intersections. The usage POST accounts for tokens without inference. The service callback purges conversation batches, not accounts.

|Method|Path|Source|
|---|---|---|
|POST|/v1/conversations/deletion-batch-purges/run|users.py:488|
|DELETE|/v1/users/store-recording-permission|users.py:676|
|GET|/v1/users/onboarding|users.py:687|
|POST|/v1/users/private-cloud-sync|users.py:727|
|DELETE|/v1/users/people/{person_id}|users.py:821|
|DELETE|/v1/users/people/{person_id}/speech-samples/{sample_index}|users.py:836|
|POST|/v1/users/migration/requests|users.py:1090|
|GET|/v1/users/migration/requests|users.py:1135|
|POST|/v1/users/migration/batch-requests|users.py:1148|
|POST|/v1/users/migration/requests/data-protection-level/finalize|users.py:1183|
|PUT|/v1/users/preferences/app|users.py:1201|
|POST|/v1/users/training-data-opt-in|users.py:1253|
|POST|/v1/users/me/byok-active|users.py:1324|
|DELETE|/v1/users/me/byok-active|users.py:1350|
|GET|/v1/users/me/subscription|users.py:1399|
|POST|/v1/users/processing-backlog/process|users.py:1548|
|GET|/v1/users/me/usage-quota|users.py:1877|
|GET|/v1/users/export|users.py:2726|
|POST|/v1/users/me/llm-usage|users.py:3036|
|POST|/v1/users/client-state|users.py:3068|
|GET|/v1/account/cutover/control|account_cutover.py:19|
|GET|/v1/users/budget-choice|budget_choice.py:58|
|PUT|/v1/users/budget-choice|budget_choice.py:85|
|POST|/v1/capture/boundary-evidence|boundary_evidence.py:16|

### Already owned or excluded

|Method|Path|Source|Disposition|
|---|---|---|---|
|POST|/v1/users/pendant-stop-feedback|users.py:352|users|
|GET|/v1/users/profile|users.py:364|users|
|POST|/v1/users/account-deletion-wipes/run|users.py:376|account deletion|
|PATCH|/v1/users/geolocation|users.py:526|users|
|POST|/v1/users/developer/webhook/{wtype}|users.py:568|usercontent|
|GET|/v1/users/developer/webhook/{wtype}|users.py:593|usercontent|
|POST|/v1/users/developer/webhook/{wtype}/disable|users.py:598|usercontent|
|POST|/v1/users/developer/webhook/{wtype}/enable|users.py:604|usercontent|
|POST|/v1/users/developer/button-event|users.py:619|usercontent|
|GET|/v1/users/developer/webhooks/status|users.py:633|usercontent|
|POST|/v1/users/store-recording-permission|users.py:665|users|
|GET|/v1/users/store-recording-permission|users.py:671|users|
|PATCH|/v1/users/onboarding|users.py:708|users|
|GET|/v1/users/private-cloud-sync|users.py:733|users|
|POST|/v1/users/people|users.py:744|usercontent|
|GET|/v1/users/people/{person_id}|users.py:766|usercontent|
|GET|/v1/users/people|users.py:786|usercontent|
|PATCH|/v1/users/people/{person_id}/name|users.py:810|usercontent|
|DELETE|/v1/joan/{memory_id}/followup-question|users.py:882|model generation|
|POST|/v1/users/analytics/memory_summary|users.py:903|usercontent|
|GET|/v1/users/analytics/memory_summary|users.py:917|usercontent|
|POST|/v1/users/analytics/chat_message|users.py:930|usercontent|
|GET|/v1/users/available-languages|users.py:1014|users|
|GET|/v1/users/language|users.py:1020|users|
|PATCH|/v1/users/language|users.py:1031|users|
|GET|/v1/users/transcription-preferences|users.py:1061|users|
|PATCH|/v1/users/transcription-preferences|users.py:1068|users|
|DELETE|/v1/users/preferences/app|users.py:1227|users|
|GET|/v1/users/training-data-opt-in|users.py:1244|users|
|GET|/v1/users/location-context-consent|users.py:1270|users|
|PUT|/v1/users/location-context-consent|users.py:1276|users|
|GET|/v1/users/me/usage|users.py:1290|entitlements|
|GET|/v1/users/me/paywall|users.py:1947|entitlements|
|GET|/v1/users/me/trial|users.py:1957|entitlements|
|GET|/v1/users/daily-summary-settings|users.py:1986|usernotifications|
|PATCH|/v1/users/daily-summary-settings|users.py:2008|usernotifications|
|POST|/v1/users/daily-summary-settings/test|users.py:2059|model generation|
|POST|/v1/users/desktop-usage/daily|users.py:2260|usercontent|
|GET|/v1/users/daily-summaries|users.py:2294|usercontent (Python until learning references refresh in Go) |
|POST|/v1/users/daily-summaries|users.py:2312|model generation|
|GET|/v1/users/daily-summaries/search|users.py:2390|usercontent (Python until learning references refresh in Go) |
|GET|/v1/users/daily-summaries/{summary_id}|users.py:2414|usercontent (Python until learning references refresh in Go) |
|PATCH|/v1/users/daily-summaries/{summary_id}/visibility|users.py:2429|usercontent|
|DELETE|/v1/users/daily-summaries/{summary_id}|users.py:2447|usercontent|
|POST|/v1/users/daily-summaries/{summary_id}/regenerate|users.py:2465|model generation|
|GET|/v1/daily-summaries/{summary_id}/shared|users.py:2572|usercontent|
|GET|/v1/users/mentor-notification-settings|users.py:2626|usernotifications|
|PATCH|/v1/users/mentor-notification-settings|users.py:2642|usernotifications|
|GET|/v1/users/me/llm-usage|users.py:2690|entitlements|
|GET|/v1/users/me/llm-usage/top-features|users.py:2710|entitlements|
|GET|/v1/users/notification-settings|users.py:2778|usernotifications|
|PATCH|/v1/users/notification-settings|users.py:2783|usernotifications|
|GET|/v1/users/assistant-settings|users.py:2866|users|
|PATCH|/v1/users/assistant-settings|users.py:2871|users|
|GET|/v1/users/ai-profile|users.py:2902|usercontent|
|PATCH|/v1/users/ai-profile|users.py:2910|usercontent|
|DELETE|/v1/users/ai-profile|users.py:2924|usercontent|
|POST|/v1/users/ai-profile/refresh|users.py:2940|model generation|
|POST|/v1/users/ai-profile/synthesize|users.py:2972|model generation|
|GET|/v1/users/me/llm-usage/total|users.py:3054|entitlements|

## Reads

The authenticated tenant comes only from apix.Call. The service callback accepts only the internal OIDC principal. Cutover reads users/{uid}/account_cutover/state and validates its uid and closed schema before projecting client fields. A missing record is legacy. A malformed record is retryable 503. The product migration fence is distinct from account deletion. Default build floors are zero. Inventory reads only protection and visibility in conversations, memories and messages. Billing receives the platform, build, version, plan identity and storefront hints for a fresh subscription. Customer quota resolution owns BYOK eligibility and shared budget priority.

## Implicit state

|Operation|Reads and side effects|Boundary|
|---|---|---|
|Recording revocation and people|Journal and enrollment authority before consent change or person delete. GCS purge follows. Individual sample deletion uses the filename then removes the original path, matching transcript and embedding.|Authority, Storage|
|Onboarding|Read user and active admission. Issue a new 20 minute session only while both completion flags are false.|Firestore transaction|
|Sync and training|Privacy revocation on disable. Pending review timestamp, optional explicit sync and training notification.|Firestore, Authority, Tasks|
|Migration|Begin privacy purge, scan metadata, group by type and level, re-encrypt text, finalize and clear marker. Conversation authority owns multipart, photo and prior cascades.|Firestore, crypt, Authority|
|App preference|Default summary bypasses catalog. Other apps require availability. Set user:{uid}:preferred_app.|Catalog function, Redis|
|BYOK|Replace provider map with HMAC-SHA256 values only and invalidate cached state.|Firestore, injected pepper and Authority|
|Subscription, quota, backlog|Fresh Stripe, plan, entitlement and held audio reads and associated recovery or provisioning effects belong to Billing. Process passes the validated request key to the manual choice and snapshot authority.|Billing, Tasks|
|Export|Eager preparation or lazy export including retained images and completion suffix. The stream receives its own live call.|Exporter|
|Accounting|Increment daily desktop, account and plan views with missing cost metadata.|Firestore, plan authority|
|Surface|Leases expire after 90 seconds. A first open triggers promotion when reporting is enabled.|Redis, Tasks|
|Budget|Capability plus cohort gate, shared six per minute limit, current UTC month and allowance. Upgrade records intent only.|Billing and budget_choice/current|
|Boundary|Five percent SHA-256 cohort, encrypted idempotent payloads, 128-entry timestamp index. Keep seven days and protect the last three hours.|capture_boundary_signals and capture_boundary_state/v1|
|Conversation callback|Drop invalid payload, dispatch generation and kind, retry on failure.|Tasks|

For the remaining routes, before mounting, supply the service authorities, including operation-keyed idempotency via Call.Operation, app access, held-content admission, cache invalidation, deployment stage, clock, secrets and random admission IDs. Tests inject deterministic implementations for these boundaries. The HTTP shell owns authentication, deletion admission, deadlines, rate limits and reason metrics.

## Crash and race table

|Interleaving|Durable result and retry|
|---|---|
|Deletion begins after HTTP admission|Fenced Firestore operations read the deletion marker in the transaction. External authorities must recheck their own fences. Redis and Firestore have no joint commit.|
|Two budget choices or midnight during allowance read|Recheck period inside each transaction. Identical replay succeeds. Different choice or stale period returns 409.|
|Boundary duplicate, reschedule or capacity failure|Read all previous envelopes before writes. Closed edges cannot reopen. Calendar starts may move. A conflict rolls back the whole batch.|
|Migration interrupted|Committed rows remain migrated. Inventory discovers remaining rows. Stale finalization returns 409.|
|Storage or notification fails after profile commit|Profile persists. Retry downstream operations by operation identity. No distributed rollback.|
|Client retries accounting|Each accepted POST increments again as in Python.|
|Stream truncates|Lazy consumer must check the final completion marker.|
|Surface promotion fails|The lease can outlive a lost wake. Subsequent closed-to-open transitions can promote again.|
