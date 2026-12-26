# GET handler effects and admission activity

Python revision `origin/main` at `c0e42f22ada23810c52af99f77352687bf488ebd`.
The audit covers every GET declared as `EffectMutation` in the two D4 batches
(`127e30db8451`) and the nine first-party integrations GETs from `0773f3d3c35f`.
Existing public, developer-key and other already-classified reads are outside the counts.

| Source | Previously mutation | Pure | Cache | Still mutation |
| --- | ---: | ---: | ---: | ---: |
| Action items | 7 | 6 | 1 | 0 |
| Workstreams | 6 | 5 | 0 | 1 |
| Screen frames | 7 | 5 | 0 | 2 |
| User content | 9 | 5 | 2 | 2 |
| Telemetry | 2 | 0 | 0 | 2 |
| User notifications | 3 | 0 | 0 | 3 |
| Pilot | 1 | 0 | 0 | 1 |
| Auth session | 2 | 0 | 0 | 2 |
| Integrations (gp-36) | 9 | 8 | 1 | 0 |
| **Total** | **46** | **29** | **4** | **13** |

D4 yields **24** reads after admission. Adding integrations yields **33**.
The pilot still calls `RegisterDevice` inside its Go handler. Counting that GET as
an admission-only read would hide a write. Of the 13 retained mutations, seven
have Python business effects and six have Go activity wrappers.

## Admission

`backend/utils/other/endpoints.py:312–409` verifies the caller, enforces fences,
records platform and device hints and may recover locked content. The two
path exceptions at lines 366–370 do not apply here. Workstream reads reach
the same dependency through `routers/canonical_task_access.py:8–17`.

Every Pure or Cache row below declares `AuthWithActivityHooks` with
`EffectPureRead` or `EffectReadWithCache`, respectively. All remain dark.
The manifest exposes `auth_activity` independently of `effect`. Full mounting
requires an activity hook. Read-only selection rejects these declarations
before construction, and `MountReadOnly` rejects them even with cache approval.
An operator must explicitly choose a reviewed `AuthReadOnly` policy for a
read-only deployment, preserve the fences and account for lost tracking and
inline recovery. Cache reads also require per-route approval at mount.
The current apid read-only selector only accepts pure reads. See the
[admission contract](readonly-auth-seam.md). No production hook or unit is installed.

## Newly classified reads

All paths use GET. Python citations are relative to `backend/routers/` unless
another directory under `backend/` is named. The effect covers helper calls,
including optional paths and cache misses.

| Path | Effect | Python evidence |
| --- | --- | --- |
| `/v1/action-items/pending-sync` | Pure | action_items.py:241–256 and database/action_items.py:1119–1158 query pending and exported rows. |
| `/v1/action-items` | Cache | action_items.py:543–581,583–696 populates a versioned list cache on misses. |
| `/v1/action-items/search` | Pure | action_items.py:700–712 queries vectors and fetches matching rows. See database/vector_db.py:1175–1214 and database/action_items.py:899–935. |
| `/v1/action-items/ids` | Pure | action_items.py:716–748 projects IDs or filters the completion bucket. |
| `/v1/action-items/{action_item_id}` | Pure | action_items.py:752–759 and database/action_items.py:344–367 read and validate one item. |
| `/v1/conversations/{conversation_id}/action-items` | Pure | action_items.py:962–972 checks conversation visibility and queries items via database/action_items.py:853–859. |
| `/v1/conversations/{conversation_id}/action-items/count` | Pure | action_items.py:986–996 checks visibility and aggregates via database/action_items.py:862–896. |
| `/v1/focus-sessions` | Pure | focus_sessions.py:57–80 pages sessions via database/focus_sessions.py:114–158. |
| `/v1/focus-stats` | Pure | focus_sessions.py:95–100 and database/focus_sessions.py:172–214 aggregate sessions in memory. |
| `/v1/workstreams/{workstream_id}/events` | Pure | workstreams.py:152–169 and database/workstreams.py:437–452 read a sequence window. |
| `/v1/workstreams/{workstream_id}/artifacts` | Pure | workstreams.py:226–237 and database/workstreams.py:484–497 list descriptors. |
| `/v1/workstreams/{workstream_id}/checkpoints` | Pure | workstreams.py:276–286 and database/workstreams.py:514–525 stream checkpoints. |
| `/v1/screen-activity` | Pure | focus_sessions.py:129–150 and database/screen_activity.py:112–144 filter activity by time and app. |
| `/v1/screen-activity/summary` | Pure | focus_sessions.py:154–171 and database/screen_activity.py:231–301 aggregate the bounded scan. |
| `/v1/frame-requests/status/{request_id}` | Pure | frame_requests.py:237–251 verifies generation and reads a snapshot via database/frame_requests.py:225–231. |
| `/v1/conversations/{conversation_id}/photos/{photo_id}/image` | Pure | frame_requests.py:80–90 and services/conversation_frame_evidence.py:16–32 verify ownership and download pixels. |
| `/v1/screen-frame-egress/settings` | Pure | screen_frames.py:171–178 reads the profile flag via database/users.py:313–321. |
| `/v1/users/analytics/memory_summary` | Pure | users.py:917–927 declares auth on the decorator and looks up the rating via database/users.py:1801–1807. |
| `/v1/users/daily-summaries` | Pure | users.py:2295–2309 reads a page and projects learning references. (Python until learning references refresh in Go) |
| `/v1/users/daily-summaries/search` | Pure | users.py:2391–2411 filters recent summaries and projects references. (Python until learning references refresh in Go) |
| `/v1/users/daily-summaries/{summary_id}` | Pure | users.py:2415–2426 validates one document. All three recap paths refresh response copies via utils/memory/recap_review.py:247–346. (Python until learning references refresh in Go) |
| `/v1/users/people` | Cache | users.py:787–807 optionally computes stats and signs speech samples by default via utils/other/storage.py:497–518,2424–2437. |
| `/v1/users/people/{person_id}` | Cache | users.py:767–783 can opt into the same signed URL cache fill at utils/other/storage.py:2436. |
| `/v1/users/developer/webhook/{wtype}` | Pure | users.py:594–595 and database/redis_db.py:692–696 read the URL without initialization. |
| `/v1/integrations/{app_key}` | Pure | integrations.py:303–332 reads grants and calendar selections via database/users.py:3064–3081 and database/google_calendar_preferences.py:13–21. |
| `/v1/calendar/onboarding/status` | Pure | calendar_onboarding.py:30–59,67–70 projects the stored calendar grant. |
| `/v1/x/connection-status` | Pure | x_connector.py:156–157 and utils/x_connector.py:679–692 read connection flags. |
| `/v1/x/posts` | Pure | x_connector.py:161–174 and database/x_posts.py:124–146 query synced posts. |
| `/v1/calendar/meetings/{meeting_id}` | Pure | calendar_meetings.py:141–164 and database/calendar_meetings.py:123–133 fetch a meeting. |
| `/v1/calendar/meetings` | Pure | calendar_meetings.py:168–191 and database/calendar_meetings.py:159–177 query a date window. |
| `/v1/messaging/links` | Cache | messaging.py:43–65 reads links and seat state. utils/messaging/access.py:30–65 refreshes the optional process-local switch cache and disables subscription provisioning. |
| `/v1/import/jobs` | Pure | imports.py:272–308 and database/import_jobs.py:97–110 list jobs by owner. |
| `/v1/import/jobs/{job_id}` | Pure | imports.py:316–354 and database/import_jobs.py:87–94 fetch one job and verify ownership. |

## Retained EffectMutation GETs

For activity wrappers, Python performs the activity in the dependency above.
The Go handler itself can write, so moving only the declaration would be unsafe.

| Path | Python evidence and reason |
| --- | --- |
| `/v1/attention-items` | pending_work.py:59–61 calls database/processing_attention.py:193–251, which resolves stale rows and can expire entries transactionally. |
| `/v1/frame-requests/pending` | frame_requests.py:255–277 calls database/frame_requests.py:593–634,941–998, which marks expired requests pruned and records cleanup state. |
| `/v1/conversations/{conversation_id}/screenshots` | screen_frames.py:347–360 submits a storage cleanup drain. |
| `/v1/users/ai-profile` | users.py:2903–2907 schedules background profile refresh. |
| `/v1/users/developer/webhooks/status` | users.py:634–657 initializes missing webhook toggles. |
| `/v1/csat/config` | csat.py:41–48 reads config. Go telemetry/routes.go:124 uses `withActivity`. |
| `/v1/announcements/pending` | announcements.py:121–169 filters announcements. Go telemetry/routes.go:163 uses `withActivity`. |
| `/v1/users/notification-settings` | users.py:2779–2780 reads preferences. Go usernotifications/routes.go:70–74 applies `withClientActivity`. |
| `/v1/users/mentor-notification-settings` | users.py:2627–2639 reads frequency. The same Go wrapper records activity. |
| `/v1/users/daily-summary-settings` | users.py:1987–2005 reads the schedule. The same Go wrapper records activity. |
| `/v3/memories` | memories.py:713–755 resolves user and device scope. Go pilot/unit.go:33,50–55 registers the device before listing. |
| `/v1/auth/authorize` | auth.py:397–413 stores the OAuth session. |
| `/v1/auth/callback/google` | auth.py:480–490 stores a temporary auth code. |
