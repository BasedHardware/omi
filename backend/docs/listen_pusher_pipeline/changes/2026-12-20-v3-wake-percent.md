# SCA-10135 — cohort owed-write wakes

After [#29397](https://github.com/BasedHardware/omi/pull/29397), Release can ramp C1 by conversation
across producers at 1%, 25% and 100%. Zero restores passes. Off still disables all three changes.
Before expanding, verify at least 15% fewer deliveries per conversation, at most 10 s added wake p95
and no settle or backoff finish delay against matched passes traffic. No deployment change here.
