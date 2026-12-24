# Late recording uploads after completion

Run `python -m scripts.late_wal_daily` from `backend/` inside a private job. Pipe one cohort through stdin. Only aggregate JSON goes to stdout. A nonzero exit invalidates the whole report. This command starts no service, reads no database and changes no upload decision.

## What can be measured

The HTTP export for POST `/v2/sync-local-files` alone cannot supply this report. It has neither the authenticated owner nor an authoritative conversation completion time. The last audio timestamp, a trace or a nearby conversation cannot stand in for either. A missing feed yields JSON `null`. For example, this is a valid unavailable day.

```sh
echo '{"day":"2026-12-22","from_ms":1797897600000,"until_ms":1798070400000,"sources":[],"rows":0}' | python -m scripts.late_wal_daily
```

A future private producer needs the following evidence, without reading audio or text.

| Feed | Event kind | Evidence required |
|---|---|---|
| completed | completed | First committed transition of the original conversation to completed. For server batch capture, use the successful finalization job's completed_at written in the same transaction as the card. Include every completed card in the UTC day, even if it had no uploads. |
| responses | 409, 503, 2xx | Final HTTP response for a file explicitly targeting that conversation_id. Authenticate the owner and prove the recording session and exact packet range. Split bundles only with per-file outcomes. |
| receipts | received | First durable server receipt of the exact file range. A successful HTTP response alone is insufficient. |
| coverage | covered | A packet comparison proved full recording coverage including that range, after receipt. Wall clock overlap, padding and silence markers cannot prove it. |
| text | text | Newly committed transcript contribution for that range in the same original card after coverage. Existing text or merely finishing a job cannot prove this. |

A producer must join these facts inside the protected job. Never log or persist the intermediate rows. Use fresh, positive integer ordinals per export. Group by authenticated owner and account generation, then original card, then validated recording session. Within that session assign a span ordinal per distinct device, source epoch, half-open frame range and packet identity. Reuse an ordinal across retries only on exact equality. Never pass actual IDs, hashes, URLs, headers, content or filenames. Omit any feed lacking complete evidence, including ambiguous mappings or sampled logs, from both the header and rows. A partial population cannot attest completeness. The server cannot observe daily phone retry or an indefinite stop (`-1`), so both remain unknown.

## Input and interpretation

The first JSON line declares the UTC day, inclusive start and exclusive end of observation in epoch milliseconds, complete feeds for this interval, and expected number of following lines. Derive the count independently before transport. Sort those lines by owner and then card. Within one card events may arrive out of order. An illustrative synthetic input follows.

```jsonl
{"day":"2024-01-01","from_ms":1704067200000,"until_ms":1704240000000,"sources":["completed","responses"],"rows":3}
{"kind":"completed","owner":1,"card":1,"at_ms":1704067200000}
{"kind":"503","owner":1,"card":1,"session":1,"span":1,"at_ms":1704070800000}
{"kind":"2xx","owner":1,"card":1,"session":1,"span":1,"at_ms":1704070801000}
```

Count refusals at least 1 or 24 hours after each completion, through the stated observation end. Compare cohorts at identical follow-up lengths. A window stays unknown until even the last completion of the day has aged enough. Each stage counts distinct owners, cards and spans once. A card can qualify through one span while other spans remain pending. Use `either` for the union since 409 and 503 can overlap. Neither code proves audio loss.

The receipt, coverage and text stages require strictly increasing proof times after the first qualifying refusal. A later HTTP success is an independent measure. A range refused again after a success can count in both `later_2xx` and `no_2xx_after_last_refusal`. Equal times do not establish order. No later success means none observed by the cutoff.
