# Request: a shared tick key and `system:` tenant for `maintd` jobs

To: `gp-18-scheduledjobs` (owner of `backend-go/cmd/maintd` and `internal/messagingmaint`), or the captain.
From: `gp-46-sweeps`. Blocks: sweeps Slices 1 and 2 (`error_class_sweep`, `app_review_config_sweep`).

## What

`messagingmaint` derives its job key from the scheduled tick and admits under the tenant `system:messaging-maintenance`
([scheduled-jobs/DESIGN.md](../../scheduled-jobs/DESIGN.md), Decision). Two more `maintd` jobs need the same three things:
the tick floored to the job's cron period, the key `<kind>:<tick>`, and a `system:<kind>` tenant on an ordered lane.

## Ask

1. Move the tick derivation into a small exported helper (for example `maintd.Tick(now, period)` in `cmd/maintd`, or a
   `rules` function in a shared `internal/maintjob` package if archcheck prefers a family-free home). It has one table test:
   a tick at `:17` with a 1 h period and a tick at `:14:59` with a 15 min period.
2. State, in `cmd/maintd/README` or `main.go`'s doc, that each subcommand gets its own kind, lane and Cloud Run job, and
   that no two subcommands share a lane.

## Why

SW-C1 (one run per tick) has to be the same rule in every `maintd` job. A copy per family would drift.

## Test

`TestTickFloorsToPeriod` (table). The sweeps families' `TestTwoRunnersOneTickSweepOnce` use the helper.
