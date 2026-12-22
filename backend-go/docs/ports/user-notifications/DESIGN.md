# User notifications

DESIGN: Port eight authenticated preference and registration routes. Keep delivery in Python.

Audited against Python `a4d6bca7aa414e2e053e3770e411cfd0c07fb91c` on Go foundation `3e2cf08ed29f5694326cc3c4c719fe76c226b5f9`.

| Routes under /v1/users | Python | State | Python business R/W | Go business R/W |
| --- | --- | --- | --- | --- |
| POST fcm-token | backend/routers/notifications.py:35–62, backend/models/other.py:13–26, backend/database/notifications.py:42–128 | Device document, timezone, schedule defaults, legacy singleton migration | 2–4R plus legacy scan and schedule read, 1–4W plus optional delete | 2–3R plus optional bounded legacy lookup, 0–3W plus optional delete |
| PUT time-zone | backend/routers/notifications.py:65–75, backend/models/other.py:29–40, backend/database/notifications.py:168–209 | Timezone and missing schedule defaults on change | 1–2R, 0–1W | 1R, 0–1W |
| GET/PATCH notification-settings | backend/routers/users.py:2768–2788, backend/database/users.py:3233–3262 | Enabled defaults true, frequency defaults 0, existing-only write | 1R, 0–1W | 1R, 0–1W |
| GET/PATCH mentor-notification-settings | backend/routers/users.py:2618–2662, backend/database/notifications.py:342–393 | Frequency defaults 0, merge can create | 0–1R, 0–1W | GET 1R, PATCH 0R/1W |
| GET/PATCH daily-summary-settings | backend/routers/users.py:1968–2038, backend/database/notifications.py:232–335 | Enabled true, hour 22, depth brief. Explicit false and zero survive defaults. | GET 3R, PATCH 0–3R/0–3W | 0–1R, 0–1W |

Go costs exclude authentication, the owner marker read in each fenced operation, transaction retries, and Firestore query minimum billing. Reads and writes use the authenticated tenant.

## Implicit state

The three GET routes only read settings. POST, PUT and all three PATCH routes mutate business state. With client activity enabled, every route can also update platform and device records after authentication and deletion checks. Redis throttles each independently for ten minutes and failures permit the write.

Timezone admission uses the installed scheduler's pinned pytz 2024.1 catalog (backend/models/time_zone_admission.py:25–33). Python's mentor and Home timezone caches are process-local. Go reads durable state directly. Python workers retain their existing TTLs after another process writes.

## Crash and race table

| Implicit state or race | Go behavior |
| --- | --- |
| Missing schedule fields vs explicit opt-out or midnight | Read and fill defaults inside the writing transaction. |
| Concurrent daily PATCH and timezone sync | Transaction retries recompute from the latest snapshot. PATCH changes only supplied fields plus defaults. |
| Registration with stale or equal order | A lower order or equal order with changed data gives 409. An exact retry leaves the timezone, timestamp and token untouched. |
| Legacy registration without order | Keeps the released-client last-writer semantics and preserves the stored order field. |
| Crash during legacy migration or registration | Token, legacy deletion, duplicate cleanup and schedule changes commit together. |
| Account deletion after HTTP admission | Every store operation checks the marker inside its fenced transaction. |

## Departures and requests

Daily PATCH and token migration use atomic transactions across writes that Python may commit separately. The shared apix body cap and deletion gate apply. Validation details use stable FastAPI issue types and locations. Go does not echo invalid registration token input. Integration round 9 approved omitting the analytics-only `Push Token Status` event.

## Subtract

Python retains POST /v1/notification (backend/routers/notifications.py:83), POST /v1/integrations/notification (backend/routers/notifications.py:97), and POST /v1/users/daily-summary-settings/test (backend/routers/users.py:2059) through U-37.
