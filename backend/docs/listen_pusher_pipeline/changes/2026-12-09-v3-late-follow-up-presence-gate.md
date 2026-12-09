# v3: measure listen presence on the instant_live_text follow-up; default-off suppression (SCA-6050)

## Why

On 2026-12-09 (ro-prod GMP, 16:56Z, 1 h) the `late` class was 59.4k of 114.6k reconcile deliveries per hour
(`omi_conversations_v3_deliveries_total`). These are the `instant_live_text` follow-ups in `triggers.enqueue`:
each write-driven wake that is refused because the minute's task name is taken enqueues one more builder task
at the end of its 15 s slot. Refused `batch_commit` wakes caused about 79 % and `finalize` about 21 %. The
follow-up exists to show new speech within about 15 s, but nobody sees that text while every app holding a
listen socket for the owner reports its transcript hidden. How often that happens is unmeasured.

## What

**Measurement (default on).** In the follow-up block only (a refused write-driven wake, with the experiment on),
`triggers.enqueue` calls `utils.stt.demand_presence.owner_presence(uid)`. That reads the listen presence hash
(`omi:live-stt:demand-v1:{stage}:{sha256(uid)}`) with one bounded Redis round trip (0.25 s connect and read
bounds; it never raises) and counts the answer on
`omi_conversations_v3_late_follow_up_presence_total{decision}`. The decision is one of:

- `would_skip`: every member is hidden with a live lease, so the heartbeat's own `_VERDICT` would answer 0.
- `visible`, `unknown`, `stale`, `no_entry`: why the owner is not hidden.
- `error`: the read failed. At most one `record_fallback(conversations_v3, demand_presence→late_follow_up,
  gate_unavailable, recovered)` is recorded per process every 5 s.
- `unconfigured`: `OMI_ENV_STAGE` or `REDIS_DB_HOST` is unset, so there is no read.
- `disabled`: `CONVERSATIONS_V3_LATE_FOLLOW_UP_PRESENCE_READ=off`, so there is no read.

The follow-up is enqueued exactly as before, and `omi_conversations_v3_wakes_total{source="late_follow_up"}`
still counts its create attempts unchanged.

**Suppression (default off).** With `CONVERSATIONS_V3_LATE_FOLLOW_UP_PRESENCE_SKIP=on`, a `hidden` answer
enqueues no follow-up and is counted as `decision="skipped"`. Every other answer still enqueues. The ramp
(registry row): 24 h of decision counts, then the owner's decision on SCA-6050, then a canary on backend-sync,
then every runtime. The Margin goal owner expands it by 2026-12-23 or removes the code.

The normal create path, scheduled (`at=`) wakes, End, settlement, `wake_key`, native-ready and Finish wakes
never read Redis.

## Correctness with suppression on

`changed` runs `store.mark_pending` before `enqueue`, so a write whose follow-up is skipped is durable pending
work, exactly as with the experiment off. Turning visible only rewrites the presence hash and wakes nothing.
The pending work is woken by the first of:

- the builder's own continuation, if the minute's pass scheduled one (`self_group`, `self_race` or `self_tail`,
  at least a minute later);
- the owner's next write-driven wake (once visible, that wake gets its 15 s follow-up again);
- the */5 sweep, which wakes owners pending for at least 10 minutes. This is the worst case, about 15 minutes.

## Limits

Presence describes listen sockets, not open apps. It cannot see a viewer on a second surface that holds no
listen socket, for example the desktop app viewing while the phone captures with its transcript hidden. With
suppression on, that viewer sees new text at the cadence above instead of within about 15 s.
