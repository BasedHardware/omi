# Request: job kinds for imports and the X first sync

To: `gp-18-scheduledjobs`, `gp-31-staged-tasks`. From: `gp-36-integrations`.

Python starts long work inside the request process: the Limitless parse
(`backend/routers/imports.py:112`, `storage_executor.submit`), the transcript coordinator (`:200-210`,
`start_background_task`), and the X first sync (`backend/routers/x_connector.py:148`). Each stages
its input on the instance filesystem (`imports.py:43,91,172`). An `apid` handler holds nothing past
its response.

Asked for:
1. A durable job kind `import.transcripts` and `import.limitless`, payload `{job_id, uid, object_key,
   language, tz, origin}`, at-least-once delivery. The worker is idempotent on `job_id` and honours
   `update_import_job_unless_cancelled` (`database/import_jobs.py:28-46`).
2. A kind `x.first_sync` whose consumer is Python's existing `sync_x_for_user` until X sync is ported.
3. Upload staging under an object-store prefix `imports/{uid}/{job_id}` (never the client file name),
   readable by the worker, purged with the job and by account erasure.

Until these exist, rows 35–38 stay in Python, and row 30 relies on the periodic
`x-connector-sync-job` for the first sync.
