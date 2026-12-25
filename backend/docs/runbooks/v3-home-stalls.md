# V3 Home delivery stalls

The hourly backend-sync age census checks current builder leases independently of
the upload symptoms in [SCA-6004](batch-stuck-census.md). Never add the two counts.
An account can have both problems.

## Respond to omi-v3-home-stalled

The muted Pipeline warning fires after five minutes with any new stall or no
usable reading in four hours. A fresh complete sample with zero new stalls clears
it. A query error keeps the previous alert state.

1. Check `time() - max(last_over_time(omi_v3_home_stalls_observed_at_seconds[4h]))`.
   Missing or at least 14,400 seconds means unknown. Check the hourly scheduler,
   census switches, index readiness, backend-sync scrape and
   `event=v3_home_stalls outcome=incomplete`. Check for a cap or RPC timeout
   before increasing any budget. The alert's fallback value of 1 means blind,
   never a headcount.
2. Read all eight series from the latest successful replica using the query below.
   Expect four causes per state. An absent series means unknown. Compare the
   affected cause with `sum by (reason) (increase(omi_conversations_v3_blocked_total[1h]))`
   and the latest builder release. Retries can inflate that counter.
3. Escalate new cases to Pipeline with aggregate counts and release times. Check
   locked appends for document size, closure limits for budget, and deletion
   fences for deleted targets. Do not change a cohort, replay, release held work
   or bypass deletion. Only after David approves restart, verify independently
   that affected people get new cards within two hours. A falling count can also
   mean intake stopped.

```promql
last_over_time(omi_v3_home_stalled_people[4h])
and ignoring(state,reason,scope)
(last_over_time(omi_v3_home_stalls_observed_at_seconds[4h])
 == scalar(max(last_over_time(omi_v3_home_stalls_observed_at_seconds[4h])) > time()-14400))
```

## Definition and limits

A nonempty builder block reason, a pending Omi recording aged at least 12h,
a newly stored pending Omi recording within 12h and no nonhidden, nondiscarded
V3 Omi card newer than 12h must coincide. Failed, deleted and pre-pairing
quarantined cards do not establish recovery. V3 uses capture time for card
`created_at`. This measures recent card coverage, not client renders or wall time
of late backfills. It excludes inactive people, cleared leases and non-pendant
sources. Reads span several queries so races can settle at the next sample.
Legacy rows missing indexed fields cannot be seen by the corresponding index.

`held` estimates the incident backlog from oldest still-pending time at or before
2026-12-24 17:46 UTC (12h before the parent report). It is not cohort membership.
`new` means crossed the threshold later and still stalled, not an hourly increment.
Each person contributes once under the current cause. Duplicate precedence is
document_too_large, closure_budget (derived or source closure), target_deleted,
other. Paths stay in memory only. No transcript, identifier or free-form cause is
exported.

## Release and disable

Release must first verify the lease field group index and three conversation
indexes in `firestore.indexes.json` are ready before rollout. Sampling
defaults on. Verify one complete backend-sync scrape before provisioning the rule.
To disable or defer sampling, pause the rule and set
`V3_HOME_STALL_CENSUS_ENABLED=false` on backend-sync. The shared batch census switch also stops sampling.
No builder writes or cleanup are needed.

One Redis-admitted pass per hour uses up to 513 projected lease reads (512
builders plus overflow detection), then at most 1 oldest, 5 newest and 17 card
reads per distinct builder. Conservative bound 12,289 document reads per pass,
294,936 per day, including empty-query minima. Four concurrent workers, 90s
coordinator deadline, no SDK retries, 10s lease and 5s evidence RPC deadlines.
An unresolved overflow, invalid clock or failed read leaves all gauges and their
observation timestamp untouched. A positive arrival or recovery within a capped
page is conclusive.
