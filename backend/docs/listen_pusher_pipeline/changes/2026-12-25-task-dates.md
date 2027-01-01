# Task dates from the spoken words

`SPOKEN_TASK_DATES_ENABLED` (on unless set to a false word) lets a new task keep the day somebody said. The notes, their
prompt and their input key do not change. When the tasks have been saved, the background job that delivers them first asks
one small question about those without a date: each task's description and the turns it cites, never the whole
conversation. The model copies the words that say when the task is due and names the day, date and hour in them. It never
calculates. `utils/conversations/task_dates.py` finds the words in those turns and counts from the moment they were
spoken, in the time zone of the recording, or the profile's when the recording has none that is valid.

- No question without a new undated task, a cited turn, a real clock (an untrusted capture time or a merge with a source
  that has no start has none) or a time zone. A failed, slow (15 s) or refused question means no date. It is not tried
  again.
- Ask only on the first task write or for new tasks from a later sync or automatic merge. Manual reprocessing,
  manual merges and rewrites of existing tasks do not ask. Later notes that repeat a task without a date keep
  the spoken one. If the conversation is
  deleted during the question, nothing is sent.
- At most six questions at once per process. With no room the tasks are delivered at once and stay undated. The export
  runs in the same job after the question, from the rows as they then stand: without those that are finished, deleted or
  in a task app. A stopping server waits for running questions before it closes the pools an export needs.
- A date is saved in one transaction, and only while the switch is on, the conversation is there, not merged away and has
  the task, and the task is the version that was first written.
- The date moves `updated_at`, so clients sync it, and leaves the same moment in the server-only `spoken_date_at`. While
  the two are equal, the date alone does not protect a donor. The rewrite uses `notes_written_at` as for a
  rewording, and the same checks on delivery and retirement markers.
- A day without an hour is due at 09:00, or at 18:00 or 22:00 when that has passed. A part of the day is morning 09:00,
  afternoon 14:00, evening and night 18:00. Nothing is due in the past.
- A task stays undated when the words fit no day or two: "soon", "next Friday" on a Monday, "Friday" on a Friday,
  "tomorrow" after midnight or in a turn that runs past it, a weekday and date that disagree, a number the answer leaves
  out, "in ten days", "a week from Tuesday", or a weekday alone beside talk of next week. So does a task another speaker
  promises to do, when the recording knows the owner's voice.
- An hour counts only with am or pm or from 13 to 23, and not when a clock change skips or repeats it. Any other hour
  gives no due time.

The route is `conv_action_items`, with its usual budget checks, own-key handling and usage records. The initial date save only updates the task. Later notes follow the saved task as for a date set by hand.
Backend Go does none of this.

## Turning off spoken dates

Set `SPOKEN_TASK_DATES_ENABLED=false` in one runtime environment change across the Python task writers.
Cover Cloud Run `backend`, `backend-sync`, `backend-sync-backfill` and `backend-integration`, and GKE
`backend-listen` and `pusher`. Roll out the setting to all serving revisions. Verify the flag in the running
services and confirm that new spoken-date attempts stop. Existing task dates are preserved.

## Monitoring

The gateway records the `spoken_task_dates` usage feature separately from other calls on the same model route.
For daily Omi-paid attempts, use `sum by (pricing) (increase(llm_gateway_spoken_task_dates_attempts_total[24h]))`.
For estimated USD, use `sum(increase(llm_gateway_spoken_task_dates_cost_micro_usd_total[24h])) / 1000000`.
The `omi-spoken-task-dates-daily` rule watches this rolling total. Check unpriced attempts and accounting
delivery failures before interpreting the estimate. Missing observations leave cost unknown.
