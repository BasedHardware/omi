# `llm_gateway_attempts` 30-day TTL

`llm_gateway_attempts` is the internal LLM gateway finance ledger (about 1.9M rows a day). It holds no user content. Attributed daily spend is kept in `llm_gateway_user_days`.

Readers: the scheduled finops run pulls the settlement frontier plus at most 14 days of gap fill, and `scripts/chat_agent_cost_report.py` defaults to 7 days. An operator backfill (`FINOPS_BACKFILL_FROM` up to 45 days, `run_unit_cost.py --backfill-from`, `pull_ledger.py --dates`) can reach further: `pull_ledger.py` refuses any date from 2026-12-16 on that is more than 29 days old, because its rows may already be gone. Dates before 2026-12-16 carry no stamp and stay readable.

## What the code does

`database/llm_gateway_accounting.record_llm_gateway_attempt` stamps every new row with `ledger_expires_at = write time + 30 days`. The rollup document never gets the field.

- **Forward + bounded legacy back-stamp.** Forward writes in both Python (`database/llm_gateway_accounting.record_llm_gateway_attempt`) and Go (`backend-go/internal/adapters/gatewaystore`) stamp `ledger_expires_at = write time + 30 days`. Pre-#28798 legacy rows can be back-stamped in bounded batches via `backend/scripts/stamp_internal_bookkeeping_ttl.py --collection llm_gateway_attempts` (dry-run default, skips `notes_v2_*` claim docs, refuses every user-data collection).
- The field is deliberately not `expires_at`: notes v2 claim documents in the same collection (`llm_gateway_attempts/notes_v2_*`, `llm_gateway/gateway/notes_operation_store.py`) already store their claim deadline in `expires_at`. A policy on `expires_at` would delete them and let a late retry dispatch again. Never enable TTL on `llm_gateway_attempts.expires_at`.
- Kill switch: `LLM_GATEWAY_ATTEMPTS_TTL=off` (also `false`, `0`, `no`, `disabled`) stops stamping new rows in both Python and Go. Rows already stamped stay stamped. To stop deletion itself, disable the policy (below).

## Enabling the policy (release owner, once, after the code is serving)

```bash
gcloud firestore fields ttls update ledger_expires_at \
  --collection-group=llm_gateway_attempts --database=omi-uc1 --project=based-hardware --enable-ttl
gcloud firestore fields ttls list \
  --collection-group=llm_gateway_attempts --database=omi-uc1 --project=based-hardware \
  --format='table(name,ttlConfig.state)'
```

`ACTIVE` is done. TTL deletion runs within about 24 hours after `ledger_expires_at` and counts as ordinary deletes, so the first deletes appear about 30 days after the code serves.

Rollback: `gcloud firestore fields ttls update ledger_expires_at --collection-group=llm_gateway_attempts --database=omi-uc1 --project=based-hardware --disable-ttl`.
