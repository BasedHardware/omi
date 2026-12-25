# Late audio of people on the Python engine

`2026-12-25-late-rollover-upload.md` and `2026-12-25-late-rollover-old-files.md` send missing speech to Go. For people on
Python these uploads were still refused. With `late_rollover_python` on for an account
(`utils/batch_pipeline/late_rollover_python.py`), Python takes them.

## Why Python intake is closed, and why this does not undo it

`BATCH_PIPELINE_PYTHON_INTAKE_REFUSE=true` (#29140, SCA-4373) stops what only Python would take, because Python intake
must reach zero before Python batch processing is turned off. Python's results were not the reason. This exception stays
small, and it can be drained:

- Only accounts its rule names. Every other upload that switch refuses is still refused, for these accounts too.
- At most two hours of missing speech a day per person (`DAY_LIMIT_SECONDS`), counted in Redis. Over it, or without
  Redis, the phone gets today's 409. A failed admission gives its seconds back. An interrupted one counts until the day
  ends, because it may have been taken.
- Its own reason, `late_rollover`, in `omi_batch_rollout_intake_total`. `held_decode`, which has to stay at 0, does.
- Once an account is on Go nothing new is taken for it. `to_python` stays refused.
- Before processing is turned off, the rule must be off and its queue empty. How to check it:
  [runbook](../../runbooks/batch-runtime-ramp.md#late-recordings-on-python-late_rollover_python).

## What decides

Words decide at any age (`_compare_words`), as for audio over 45 days old. So nothing here depends on how Python cut a
recording into units, or on where silence stood between two files. For younger audio, live sound without words also
refuses (`live_sound`), since a unit may still turn it into words. Over 45 days, `late_rollover_old_files` is needed
too.

What Python has heard for this repair counts as there only where a conversation has its words. If the same speech comes
again in another bundle while its words are still on their way, it is refused (`unfinished`, `no_words`).

The account may move to Go in the meantime. Go does not know what Python was given. So on the Go path the same upload
still gets Python's first answer, by the rules for a repeat below, and any other upload whose files a unit of this
repair touches is refused (`other_conversation`), whatever became of the unit. That is one point read and one query more
for each upload that the Go path compares.

An owner row may be missing, may lack the engine, or may say `python` with an epoch. All three are Python. After a time
on Go, a receipt that came back with the account answers the same upload. Otherwise Go is asked what it heard, and when
it does not answer the phone keeps the file.

## Always a conversation of its own

- The units carry `own_run` in their `ProjectionBinding`. The projector stores it as the clock run of the new
  conversation, and assignment never joins two different runs. The mark leaves `clock` at `device`.
- A projector that does not know `own_run` cannot read the binding. It stops at that upload: the speech is neither
  joined nor lost, but the person's later recordings wait. So `backend-integration` and then `backend-sync` must run
  this version before the rule names anyone.
- Speech between one and three days old would be announced as new, so the phone waits (`wait_for_quiet`), also when newer
  speech comes in the same upload. After three days every Python conversation is quiet, with v3 cards or without.
- Units are at most 600 s long, which every language can take.

A unit without minutes would be parked, and closed intake never releases those. So the minutes that are left must pay
for everything sent that day and ten minutes more (`SPARE_SECONDS`), else the phone keeps the file
(`python_no_minutes`). The ten minutes are for live listening before the GPU gets to the unit. If that uses up more, the
unit is parked (`allowance_held`) and the queue below does not empty. The phone keeps its file until the job is complete.

The rest is as in the main rule: cutting at every hole between files, one late upload at a time per account and two per
process on both engines together, and 60 s of work.

The originals are linked to the conversations of that time and to the new one. Python joins the speech to no other, so
deleting one that only stands near leaves the files.

Python also stores each piece of speech for its workers, before the last check of the upload. If that check refuses it,
no unit names these copies. The sweep that exists for this (`database/batch_pipeline_staging.py`) hands them to the
clean-up, two hours after the time set for writing them. If the account moved to Go in that moment, the sweep leaves
them, as it does for any other upload.

When the phone sends the same upload again, it gets the first answer only while the originals are stored and none of
their conversations was deleted, else the refusal (`not_stored`, `deleted`). They are not stored again as on Go. An
upload that Python gave up on is refused too (`python_failed`).

Deleting the recording stops its speech at every later step. If that happened right before projection, the unit could
not be settled and the person's queue waited behind it. `ProjectionSession.guard` now settles it, also for the recovery
uploads that already used this check.

Accepted uploads count as `python_*` in `omi_record_wal_handoff_late_rollover_uploads_total`, their speech as
`python_sent` in `omi_record_wal_handoff_late_rollover_seconds_total`.

Rollback: deactivate `late_rollover_python`. Files are refused again, and what was accepted still becomes a conversation.
