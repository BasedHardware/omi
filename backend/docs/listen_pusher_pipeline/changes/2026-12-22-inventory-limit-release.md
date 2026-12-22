# Release inventory-limit recordings in reviewed batches

SCA-6215. About 770 long desktop captures (7 to 24 hours, 2,500 to 6,900 raw packs each) never admit: the record
drain lists at most 4096 objects, so they stay `record_pending` with an empty conversation. They stay refused by
default. `backend/scripts/release_inventory_limit_recordings.py` is the only way to admit one.

The drain stamps `record_inventory_limited_at` on a row each time it hits the limit. The command reads those rows and
selects English recordings whose capture began more than 96 hours ago, newest first. It stamps `record_inventory_release`
and `available_at = 1`, so bulk stock sorts behind fresh audio. A stamped row lists up to 16384 objects, its units run at
backlog priority, and one drain pass holds at most two such inventories. The kill switch `RECORD_INVENTORY_RELEASE=off`
ignores every stamp; a released row that was not yet admitted then lists at 4096 and keeps its normal retry.

Limits: the first batch is 10 recordings, and more needs `--mark-reviewed`. Total audio is capped at 5000 hours: GPU
time at about $0.0062 per audio hour plus the high model estimate stays under $100. Vendor speech is not used: the
command skips every non-English row and the rows keep their own routing. Entitlement, language authorization and the
privacy fence run unchanged inside admission.

Notifications: a capture older than the 72-hour enrichment age with a trusted clock is stamped the historical tier
(`config/historical_tier.py`, `database/batch_pipeline_projection_session.py:632-669`). It gets a transcript and a
deterministic title only: no memories, tasks, reminders, apps, webhooks or notifications, and its summary runs when
the owner opens it. The 96-hour age rule keeps released rows past that gate. A capture whose clock is untrusted keeps
full processing, so the first 10 are the check.
