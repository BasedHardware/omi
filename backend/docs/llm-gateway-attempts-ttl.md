# `llm_gateway_attempts` 30-day TTL

`llm_gateway_attempts` is the internal LLM gateway finance ledger (about 1.9M rows a day). It holds no user content. Attributed daily spend is kept in `llm_gateway_user_days`.

Readers: the scheduled finops run pulls the settlement frontier plus at most 14 days of gap fill, and `scripts/chat_agent_cost_report.py` defaults to 7 days. An operator backfill (`FINOPS_BACKFILL_FROM` up to 45 days, `run_unit_cost.py --backfill-from`, `pull_ledger.py --dates`) can reach further: `pull_ledger.py` refuses any date that is more than 29 days old, because its rows may already be gone. The chat cost report applies the same limit, including back-stamped history.

## What the code does

`database/llm_gateway_accounting.record_llm_gateway_attempt` stamps every new row with `ledger_expires_at = write time + 30 days`. The rollup document never gets the field.

- Firestore TTL ignores unstamped rows. Only Release runs the one-time back-stamp below.
- The field is deliberately not `expires_at`: notes v2 claim documents in the same collection (`llm_gateway_attempts/notes_v2_*`, `llm_gateway/gateway/notes_operation_store.py`) already store their claim deadline in `expires_at`. A policy on `expires_at` would delete them and let a late retry dispatch again. Never enable TTL on `llm_gateway_attempts.expires_at`.
- The Go gateway port (`backend-go/internal/adapters/gatewaystore`) uses the same field and 30-day duration on attempt creation.
- Kill switch: `LLM_GATEWAY_ATTEMPTS_TTL=off` (also `false`, `0`, `no`, `disabled`) stops stamping new rows. Rows already stamped stay stamped. To stop deletion itself, disable the policy (below).

## Enabling the policy (release owner, once, after the code is serving)

```bash
gcloud firestore fields ttls update ledger_expires_at \
  --collection-group=llm_gateway_attempts --database=omi-uc1 --project=based-hardware --enable-ttl
gcloud firestore fields ttls list \
  --collection-group=llm_gateway_attempts --database=omi-uc1 --project=based-hardware \
  --format='table(name,ttlConfig.state)'
```

`ACTIVE` is done. TTL deletion runs within about 24 hours after `ledger_expires_at` and counts as ordinary deletes, so back-stamped rows older than 30 days can be deleted immediately.

Rollback: `gcloud firestore fields ttls update ledger_expires_at --collection-group=llm_gateway_attempts --database=omi-uc1 --project=based-hardware --disable-ttl`.

## One-time Release procedure (SCA-6847)

Deploy FinOps, chat cost and admin reader guards and verify writer stamping first. Verify the policy above is ACTIVE.
Apply the field-exemptions workflow before back-stamping. Verify the ledger_expires_at
index configuration is explicitly empty and its separately managed TTL remains ACTIVE.
Use a single runner on the named database. Keep the segment JSON receipts including cursors private. From backend:

```bash
python scripts/backstamp_gateway_attempts.py --limit 1000
python scripts/backstamp_gateway_attempts.py --apply --prior-writes 0 --limit 8999000
```

The first command only counts. Restart from the beginning for the first apply.
For each subsequent segment pass the last successful apply's `--after ID` and
`--prior-writes N` from its cumulative_writes. Stop on eof, error, budget or cap.
The cursor is a document ID and remains usable after TTL deletes that document.
Each atomic page updates at most 400 matching attempt IDs using Firestore creation
time + 30 days and an update-time precondition. Claims, unknown rows and existing
stamps are skipped. A conflict aborts the page. On an ambiguous commit reserve the
entire uncertain page against the budget before resuming from the last confirmed
cursor. After interruption reserve all reads and possible writes since that checkpoint.

Check the daily registry first. Across all runs allow at most 9M document reads/day
including dry runs, retries and empty queries, one update and eventual TTL delete
per eligible row, at most 86,350,000 updates total. Stop before the approved
~$62 spend including reads and deletes, even if the scan is incomplete.
Rollback stops the runner and disables the policy above. Already deleted rows
cannot be recovered by disabling TTL. Keep historical reader guards in place.
