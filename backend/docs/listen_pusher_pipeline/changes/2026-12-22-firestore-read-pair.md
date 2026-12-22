## SCA-10386 · Offline control for #29245

**No live allocation or booking.** The source constant `CONTROL_PERCENT = 0` has no runtime
override. Only offline tests replace it. The four [sync](../sync-and-recovery.md#sync-storage-round-trips)
and [conversation](../conversations-v3.md#day-pagination-and-reconcile-reads) switches retain
their shipped defaults and independent emergency stops. A later allocation change requires
a separate reviewed change and explicit RELEASE_GO.

For both services, take the first eight SHA-256 bytes of UTF-8
`firestore_read_pair_v1:<owner>` as an unsigned big-endian integer modulo 100.
Buckets below the approved percentage run the four prior paths concurrently with the rest.
At the offline 50% split, synthetic `u` is control and `owner-a` treatment.
The authenticated owner and the OIDC-verified reconcile body's owner bind at the request
boundary. The document owner assigns writes, including mixed-owner commits. Missing,
conflicting and pre-auth observations are excluded. Any non-100 read switch or active
privacy shadow invalidates the pair. Keep the underlying `conversation_list_cursor`
and compatible mobile builds fixed and verify keyset paging works before evaluating.
The day switch alone cannot enable that dependency.

### Concurrent 24-hour queries

Margin evaluates each expression as an instant query at **one identical UTC end time**
after a full stable day. Use the same project, job and service filter for every expression.
Inspect by revision and service before summing. Include all serving Python writers and
workers or block. A missing series, a partial scrape or a sample before the first counter
scrape cannot establish zero. Review both ends of the window for late terminals.

```promql
sum by (arm, origin, service_name) (increase(omi_read_pair_reads_total{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h]))
sum by (arm, origin, engine, response) (increase(omi_read_pair_requests_total{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h]))
sum by (arm, lane, engine, outcome) (increase(omi_read_pair_uploads_total{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h]))
sum by (arm, lane, response) (increase(omi_read_pair_responses_total{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h]))
sum by (arm, writer, source, outcome) (increase(omi_read_pair_rows_total{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h]))
sum by (arm, header, paging) (increase(omi_read_pair_pages_total{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h]))
sum by (arm, journal, comparison) (increase(omi_read_pair_recovery_total{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h]))
sum by (arm, outcome, clock) (increase(omi_read_pair_terminals_total{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h]))
histogram_quantile(0.95, sum by (arm, le) (increase(omi_read_pair_terminal_seconds_bucket{job="omi-cloud-run-application-metrics",service_name=~"backend|backend-sync"}[24h])))
```

Compute each rate by arm after checking coverage. Substitute the four exact route templates
from `database/firestore_read_pair.py` as the origin keys. Cross-check read totals including
exclusions with `omi_firestore_billed_reads_by_origin_total` and changed rows with
`omi_conversation_rows_changed_total` using the same increase and service filter.

| Input | Sum within each arm |
| --- | --- |
| upload_reads, status_reads, list_reads, reconcile_reads | Billed-equivalent reads for each corresponding origin |
| first | Upload outcomes batch + wal + covered legacy, once per winning receipt across lanes and engines |
| changed, reconcile_changed | Changed rows across writers, then the subset with source reconcile |
| fresh_attempts, fresh_accepted | All fresh responses, then fresh HTTP 202s. Separately check fresh first receipts per attempt |
| eligible, opt_ins, opt_in_cursors | Day-shaped pages, those requesting the day header, then opted-in pages that executed a decoded keyset |
| recovered, terminal_p95 | Matched recovered journal comparisons and the latency quantile in seconds |

* V1 and new legacy creation are retired. The legacy hook only observes actual new v2
  admissions. Never infer firsts from a 202, a retry, an adoption or a prior-owner fence.
  Go counts an accepted submit once, including multi-post uploads. Cache hits are retries.
  Engine reflects the pin until receipt evidence is available. Compare successful Go share
  separately and keep direct Go traffic outside the Python numerator. Disclose unknown
  lanes, unresolved failures, conflicts and unproven successes. Some refusals precede
  durable lookup and cannot reveal whether this is a retry.
* Within each Commit count distinct conversation paths whose update time equals commit
  time. Earlier updates are no-ops. Hard deletes count acknowledged operations on distinct
  paths even if already absent. BatchWrite updates without a comparable commit time are
  unclassified. Deadline and unavailable exceptions are ambiguous. Keep all three categories
  outside changed rows. A reconcile row is already in the list denominator.
* Terminal clocks use the committed ledger's creation stamp or original held-member/WAL
  acceptance and the first observed completion, partial or settlement. A partial upgrade
  does not reset the clock. Report deleted outcomes separately. A lost commit reply, a
  process crash, a converted hold, direct Go writes or a Go-only terminal can leave a gap.
  Polling the same terminal repeatedly cannot repair it. The histogram covers observed Python
  transitions. Require independent first-terminal counts and latency for uncovered routes.
* Header opt-in survives control's offset fallback. A malformed, killed or disabled cursor
  is a fallback. Use both date bounds spanning 23–25 hours (one second tolerance at the lower bound), default visibility and no extra filters. This is an eligibility proxy. Confirm the exact day
  request shape and build mix with the client before using this fraction.

### Release gate and reversal

1. Keep SCA-9435 custody/routing stable. Freeze Go weights, SCA-3504 polling, SCA-6050
   coalescing, privacy shadow, bookmarks, client builds and worker mix. Compare polls/first
   and reads/poll. Attribute no frequency change here. Require complete scrapes on every
   serving revision, including workers, and no unexplained exclusions or counter differences.
   The nine families create no sample children while off. With 3 arms, 4 origins, 3 engines,
   3 lanes, 8 upload outcomes, 5 writer families, 2 sources and 4 row outcomes the upper
   bound excluding creation timestamps is 759 series per process (546,480 samples/day at
   120 s). Check actual exporter overhead and headroom under the 15k/25k scrape caps.
   No extra storage requests or durable writes. Budget ingestion separately.
2. In an isolated environment run identical synthetic captures in both arms with a
   compatible client. Include a fresh upload, lost reply and retry, interrupted offline WAL,
   restart, reconnect and replay. Confirm one original receipt per accepted bundle, retained
   audio while pending and a single first terminal with the original clock. Reconcile Go
   and Python receipts independently. Repeat on each active lane and engine.
3. In both arms seed tied timestamps across two pages. Edit an unseen title, delete the
   anchor and another unseen row, insert a new head, continue and refresh. Compare the
   rendered list with the expected ordered set after refresh and cold restart. Check the edit
   appears once and both deletions stay absent, including with an expired cursor and kills.
   Offset continuations can shift under mutation. Compare each continuation with its own
   current offset or bookmark oracle. Server ACKs prove neither rendering nor local recovery.
   Record only aggregate expected and verified counts by arm. Require zero failed checks.
4. Pipe a JSON object with `control` and `treatment` objects into
   `python scripts/check_read_pair.py` from backend. Each contains the numeric table inputs,
   `fresh_expected` and `fresh_verified`, likewise for terminal, recovery, edit and delete,
   and `gaps` (count every incomplete, unmatched or unsafe check, including absent independent
   evidence). Do not fill missing fields with zero. Exit nonzero blocks review. Passing
   gives four rates and grants no approval. For combined reduction compute
   `1 - sum(treatment_rate * control_units) / sum(control_reads)`. Margin owns the
   25% test, settled billing cross-check and ledger. Instrumentation earns $0/day.
5. Before any live assignment require Release to specify exact revisions, allocation,
   start/end, fresh acceptance and terminal latency limits, owner and reversal. Stop for
   custody/refusal regressions, edit/delete divergence, broken recovery, sample loss or
   a kill. Restore the zero-allocation revision across services, preserve any operational
   kills, verify prior defaults and no new pair samples, and discard the mixed window.
   Never change Go routing as part of this reversal.
