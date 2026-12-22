DESIGN: integrations, Slice 1

The unit owns 12 GET routes and one POST search. No binary mounts it.
Production owner views, OAuth, callback delivery and background workers are outside this slice.

## Reads

| Python router under backend/routers | Data and ownership | Effect |
| --- | --- | --- |
| integrations.py, calendar_onboarding.py | Connection flags, calendar scope and selections | Pure read |
| x_connector.py | Connection status and ordered or kind-filtered posts | Pure read |
| calendar_meetings.py | Meeting detail and date window | Pure read |
| messaging.py | Channel links, entitlement, switch and seat state | Read with cache |
| imports.py | Import jobs by owner and job detail | Pure read |
| integration.py | Memories, conversation list and search, tasks | Pure read |

Status, posts and meetings use tenant-relative paths in docstore.ReadTenant.
Messaging needs one FencedRead snapshot spanning tenant links, global configuration
and channel capacity. Switch and plan lookups run at most once per attempt.
With no seat limits the shared-read fixture spends five reads including admission.
Import jobs live at the database root. Detail checks the stored uid in FencedRead.
The list filters and rechecks uid and holds the deletion fence across the separate
root scan because ScanCollection has no transaction equivalent.

## Implicit state

Python's get_current_user_uid in utils/other/endpoints.py may record platform and
device activity and recover locked content. All nine first-party policies require
[activity hooks](../apix/readonly-unlock-inventory.md). The messaging
switch can refresh a local cache. The other eight handlers only read.

The other four routes verify an app key, check the deletion gate, read app metadata
and Redis enabled_plugins membership, then require the appropriate capability.
Redis membership is read without populating a cache. Search takes a POST body
for query parameters. Owner ports must provide read-only, tenant-fenced projections.
Tests supply synthetic projections. No external provider is contacted.

## Crash and race table

| Event | Outcome |
| --- | --- |
| Deletion starts between admission and a fenced read | Refuse on the transactional marker. An unreadable gate returns unavailable. |
| Transaction retries | Rebuild results and per-attempt messaging lookups. No writes to replay. |
| Foreign import job ID | Return the same 404 as an absent job. |
| Process exits during a query | No durable work or receipt remains. |
| Owner projection missing | Fail closed. Never substitute raw owner documents. |
