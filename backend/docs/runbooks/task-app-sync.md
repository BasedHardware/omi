# Task app sync (Todoist, Google Tasks)

Tasks Omi created in Todoist or Google Tasks follow that app. Finished, reopened,
retitled, new date and deleted come back to Omi; when both sides changed a field, the
outside app wins. A change made only in Omi goes out once. Omi never imports a task it
did not create.

Code: `utils/task_app_sync.py` (the pass), `utils/task_app_compare.py` (who wins),
`utils/task_app_feeds.py` (the two apps), `database/task_app_sync.py` (storage),
`routers/task_app_sync.py` (scheduler route, Todoist webhook).

## Turn on

1. Deploy the two `task_integrations` indexes in `firestore.indexes.json`.
2. Set `TASK_INTEGRATIONS_PULL_ENABLED=true` on every service that runs the backend image,
   since any of them can edit, delete or export a task.
3. Add a `task-app-sync` job to `deploy/scheduler/jobs.yaml`, copied from
   `candidate-integration-sweep`: every 5 minutes, `attempt_deadline: 600s`, target
   `/v2/task-integrations/sync` on `backend-integration`, which has the Google Tasks and
   Todoist client credentials. Keep the audience.
4. Optional, for Todoist changes within minutes: in the Todoist app console set the webhook
   to `https://<api host>/v2/integrations/todoist/webhook` with the `item:updated`,
   `item:completed`, `item:uncompleted` and `item:deleted` events. Todoist sends events only
   for people who connect after that; the hourly read covers everyone else.

A person joins at their next automatic export. The first pass reads the current state and
catches up tasks exported earlier.

## Turn off

Pause the job or unset the switch. Nothing is read, written or stored after that; fields
already stored on tasks are ignored.

## Calls

| | Todoist | Google Tasks |
|---|---|---|
| Regular read | 1 `POST /sync` with the stored token | 1 `tasks.list` per followed list with `updatedMin` |
| How often | hourly while tasks changed in the last 7 days, else every 6 hours | same |
| Also due | an edit or deletion in Omi, a webhook | an edit or deletion in Omi |
| Write | 1 request per 50 changed tasks | 1 request per changed task |

## Failures

`omi_task_app_failures_total{app,reason}` counts every failure; see
[delivery-outcomes](delivery-outcomes.md). A failed read applies nothing and keeps the feed
position. The wait doubles from 10 minutes to at most 24 hours, and is at least what the app
asked for. After a refused sign-in the app is not called until the person reconnects.

A task is deleted or finished in Omi only when the app says so. One that is missing, or whose
list is gone, stays as it is.
