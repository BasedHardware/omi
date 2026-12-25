# V3 Home delivery stalls

The hourly backend-sync age census checks current builder leases independently of
the upload symptoms in [SCA-6004](batch-stuck-census.md). Never add the two counts.
An account can have both problems.

## Respond to omi-v3-home-stalled

The muted Pipeline warning fires after five minutes with any new stall or no
complete reading in four hours. A missing new cause bucket on the chosen replica
also fires, even if its previous zero remains in the four-hour range. Every bucket
must share the selected clock’s latest scrape timestamp. The census uses the start
of the pass to classify people and calculate ages. It timestamps publication only
after updating all gauges. A zero scraped during the reads belongs to the prior pass.
A complete sample with zero new stalls clears the warning. A query error keeps the previous alert state.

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
(last_over_time(omi_v3_home_stalled_people[4h])
and (max_over_time(timestamp(omi_v3_home_stalled_people)[4h:1m])
  == ignoring(state,reason,scope) group_left()
  (max_over_time(timestamp(omi_v3_home_stalls_observed_at_seconds{scope="all"})[4h:1m])
    >= (last_over_time(omi_v3_home_stalls_observed_at_seconds{scope="all"}[4h]) == scalar(max(last_over_time(omi_v3_home_stalls_observed_at_seconds{scope="all"}[4h])) > time() - 14400)))))
```

## Moving Home with recordings set aside

A recent eligible card excludes a person from the stall count. When the builder
still skips one or more pending pendant recordings for that person, the same
observation reports three separate gauges. To read each one, replace both
occurrences of `omi_v3_home_stalled_people` in the query above with its name.

| Gauge | Meaning |
| --- | --- |
| `omi_v3_home_set_aside_people` | Distinct people with a visible card within 12h and active set-asides |
| `omi_v3_home_set_aside_recordings` | Distinct still-pending pendant recordings for those people |
| `omi_v3_home_set_aside_median_age_seconds` | Median time since those recordings became pending, weighted by recording. Divide by 86,400 for days. Interpret only with a positive recording count. |

A successful pass can clear the block reason while holds persist. The second
lease query therefore runs independently of that reason. It applies the builder's
size and head switches, 24h hold expiry and pull-back rules. The recording read
excludes resolved, deleted and newly re-pended obligations. Pending age can far
exceed 24h when a hold renews. This group needs neither a fresh upload nor 12h
of waiting. It does not fire the stopped-Home warning. If it grows, compare hold
and recovery trends before escalating to Pipeline.

## Definition and limits

A nonempty builder block reason, a pending Omi recording aged at least 12h,
a newly stored pending Omi recording within 12h and no nonhidden, nondiscarded
V3 Omi card newer than 12h must coincide. Failed, deleted and pre-pairing
quarantined cards do not establish recovery. Completed rule discards stay hidden
even when the stored discarded flag is false. The check honors restore, starred,
has-photos and user-folder flags. It does not fetch titles or photo content,
so curation evidenced only by those fields can be missed. V3 uses capture time for card
`created_at`. This measures recent card coverage, not client renders or wall time
of late backfills. It excludes inactive people, cleared leases and non-pendant
sources. Reads span several queries so races can settle at the next sample.
Legacy rows missing indexed fields cannot be seen by the corresponding index.

`held` estimates the incident backlog from oldest still-pending time at or before
2026-12-24 17:46 UTC (12h before the parent report). It is not cohort membership.
`new` means crossed the threshold later and still stalled, not an hourly increment.
Each person contributes once under the current cause. Duplicate precedence is
document_too_large, closure_budget (derived or source closure), target_deleted,
other. Both `full_locked_held` and `document_too_large` use the full-document
bucket. Only pending age determines held versus new. Paths stay in memory only. No transcript, identifier or free-form cause is
exported.

## Release and disable

Release must first verify both lease field group indexes and three conversation
indexes in `firestore.indexes.json` are ready before rollout. Sampling
defaults on. Verify one complete backend-sync scrape before provisioning the rule.
To disable or defer sampling, pause the rule and set
`V3_HOME_STALL_CENSUS_ENABLED=false` on backend-sync. The shared batch census switch also stops sampling.
No builder writes or cleanup are needed.

Per Redis-admitted hour, the lease scans read at most 513 blocked and 257
set-aside builders including overflow sentinels. Each of up to 512 blocked
builders costs at most 1 oldest and 5 newest recording reads. The union of at
most 768 builders costs up to 17 card reads each. At most 2,048 recording
lookups verify current holds. The conservative ceiling is **18,946 document
reads per hour or 454,704 per day**, including empty-query minima. Four concurrent
workers, 90s coordinator deadline, no SDK retries, 10s lease and 5s evidence RPC
deadlines. An unresolved overflow, invalid clock, incomplete recording batch or
failed read leaves all gauges and the observation clock untouched. A positive
arrival or recovery within a capped page is conclusive.
