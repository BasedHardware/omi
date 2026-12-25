# Automatic held-audio release looks only at units that came due today

`IdleGate` (`backend/utils/backlog_release.py`) now counts ready units whose `available_at` falls in the last 24
hours. Before, it counted every ready unit.

About 11,170 `recent` units stand behind queue heads the privacy fence refuses (#27923). No GPU can take them, so they
stay `ready`, and the gate needs fewer than 64. On 2026-12-13 the claimable count was 0 while the gate answered
`not_idle` 2,449 times in 48 hours. 193 owners had an automatic release open, 157 of them with no priority hours left,
about 1,660 audio hours in all.

A real backlog still closes the gate: on 2026-12-10 about 190,000 of the 290,000 waiting units had come due within a
day. The thresholds, the owner's 5 hours a day, the fleet budget (20 audio hours an hour, 400 a day) and the kill
switch `BACKLOG_RELEASE_ENABLED` are unchanged. The HPA signal and the parked queues themselves are not touched;
those stay with #27923.

Contract: [`stt-cap-dispatch.md`](../../stt-cap-dispatch.md), the Idle row.
