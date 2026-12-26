# Android production rollout brake

Manually dispatch Codemagic workflow `android-rollout-brake` with `BRAKE_ACTION=status|halt|resume|stage`
and `BRAKE_VERSION_CODE=<exact code>`. Mutations also require `CONFIRM=brake`.
Read status first, perform the authorized action once, then read status again. Keep each
Codemagic build ID and its `BRAKE_RESULT` line. A failed or uncertain mutation requires
a fresh status read before another action; never blindly retry it.

Before even a status read, disable `mobile_rollout_watch.yml` and `mobile_daily_train.yml`,
and pause `app-review-config-sweep-hourly` through the reviewed scheduler manifest path.
The tool checks that both workflows are manually disabled, their GitHub runs have
completed, and the scheduler job is `PAUSED`, failing before opening a Play edit if any
writer cannot be verified quiesced. Also wait for previously dispatched Codemagic
`mobile-daily-train`, `mobile-rollout-advance`, and `mobile-store-promote` builds to finish.
After pausing the scheduler, confirm any request it already started has finished in
Scheduler history or backend-sync logs. Do not run any other Play writer or use Play
Console concurrently. GitHub dispatch completion does not prove the Codemagic build it
started has finished.

The brake reads Scheduler state through the existing `google_play` Codemagic identity
(`GCLOUD_SERVICE_ACCOUNT_CREDENTIALS`) using the read-only Cloud Scheduler API. That
principal must already have `cloudscheduler.jobs.get` for this job. Missing credentials,
an authorization error, or an unreadable response fails closed before any Play edit; the
brake does not create or change credentials or IAM bindings.
Confirm that Play Console has no unrelated changes waiting to be sent for review.
`CONFIRM=brake` attests these operator prerequisites in addition to authorizing the
selected status change.

These are operator prerequisites: the tool does not hold a distributed lock against
other Codemagic workflows, other API users, or Play Console. Concurrent edits invalidate
one another, so a new writer can still make the operation fail closed. Keep the writers
disabled until the separate final status is verified; do not restore them without the
release owner's approval. The brake never re-enables them itself.

## One person cannot sign in, pay or record

When one confirmed person on the staged build cannot sign in, pay or record, halt
first and investigate afterwards. Telemetry does not decide this case. In Play Console,
open Production → Releases → Manage release → Halt rollout, and check that the release
then shows as halted. This does not wait for the steps above, and the train never touches
a halted release. If the Console is not available, use `BRAKE_ACTION=halt`. Then tell the
release owner the version code, the time and what the person could not do.

## Replacing a halted release

`BRAKE_ACTION=stage` replaces a halted release with a fixed build. It takes
`BRAKE_VERSION_CODE=<new code>`, `BRAKE_SUPERSEDES_VERSION_CODE=<halted code>`,
`BRAKE_USER_FRACTION=<0..1>`, a one-line `BRAKE_NOTES_LINE` and `CONFIRM=brake`. It refuses unless production holds
the superseded code as `halted` beside completed releases only, the new code sits alone
on internal or alpha under one newer marketing version, and the fraction does not exceed
the halted one. It writes one `inProgress` release named with the train's gate receipt
(`1.0.569 (gate YYYY-MM-DD-HHMM)`) so the ladder can advance it later. Notes copy the
halted release's What's New and append `BRAKE_NOTES_LINE` (replacing the last line when
appending would pass Play's 500-character limit) to en-US and to every locale
holding the identical English text; real translations stay unchanged. Completed releases
stay untouched. Read status of the halted code first and of the new code afterwards.
Stage also keeps the weekly limit of the daily train ("Daily store train" in
`.github/agent-docs/mobile-release-process.md`). GitHub variables do not reach this
workflow, so pass `ANDROID_WEEKLY_EXCEPTION` or `ANDROID_RELEASE_STARTED` in the dispatch
when one is needed. Halt, resume and status never check the limit. Stage also needs
`ANDROID_SUBMIT_ALLOWED_BUILD` in the dispatch, naming the new version as `X.Y.Z/build`.
The daily train has the narrower held-mode sibling of this operation (2026-10-29,
`plan_held_supersede` in `mobile_daily_train.py`): while Play holds changes for review it
replaces a train-written held (not halted) staged release with the gate-pinned newer
build at the same fraction. A halted release still needs this brake — the train never
touches one.

Halt and resume change status only. Country-targeted mutations are explicitly unsupported:
Play allows `countryTargeting` only on `inProgress` releases, and stripping it would change
more than status. Use an approved Play Console procedure for those releases. A brake
commit uses `ERROR_IF_IN_REVIEW` to refuse cancellation/resubmission of existing
reviews. The brake never commits a held change, because a held change only queues for
Console review and leaves current exposure as it is. If Play answers that it requires
manual review submission, halt, resume and stage commit nothing and report it. Make the
change in Play Console (Test and release → Production/track → rollout), then verify the
live track there. `promote.CHANGES_NOT_SENT_FOR_REVIEW` does not affect the brake.
Readback must match the complete expected production track, including its original fraction.
Unused-edit cleanup failures emit a static warning without hiding a verified result.

While Play changes are held for review, a manual production submission is written as a
`draft`. That draft blocks `BRAKE_ACTION=stage`, which requires completed releases beside
the halted release. During an incident, handle the draft and halted rollout directly in
Play Console; do not stage through the brake until production contains only the expected
completed base plus the halted release.

Google's contracts: [edit concurrency](https://developers.google.com/android-publisher/concurrency-considerations),
[commit review behavior](https://developers.google.com/android-publisher/api-ref/rest/v3/edits/commit),
and [release field constraints](https://developers.google.com/android-publisher/api-ref/rest/v3/edits.tracks).
