# v3: a hidden owner's follow-up takes the next minute's task name (SCA-6050)

## Why

At ro-prod GMP on 2026-12-18 (24 h windows ending 06:58Z), `POST /v1/conversations-v3/reconcile` billed
139.8M Firestore reads/day over about 2.26M builder passes, about 62 reads a pass. The instant_live_text
follow-up's presence read answered `would_skip` 1.41M times/day: every live session of the owner had the
transcript hidden.

With `CONVERSATIONS_V3_LATE_CADENCE_RELAX` on (Margin 50 W2D), such a follow-up is due at the end of the
minute, which is the first second of the next one. Two other tasks are due at about that time:

- The next minute's first write creates that minute's ordinary task (`<prefix>-<minute>`), about a second
  after the follow-up.
- The builder's `self_group` continuation is due at the earliest `now + 1 minute`, also under the plain minute
  name. It created 429k tasks/day.

The follow-up had its own name (`<task>-late-<second>`), so it never deduplicated against either task. Each
minute boundary of hidden speech paid for two passes, and the second one mostly re-read what the first had
just grouped.

## What

`triggers.enqueue`: when the relaxed cadence moves a hidden owner's follow-up to the minute's end, and
`CONVERSATIONS_V3_LATE_FOLLOW_UP_MINUTE_NAME` is on (the default), the follow-up is named
`<prefix>-<next minute>`. It keeps the same due second, queue, route and payload.

- **No task holds the name yet.** The follow-up creates it. The next minute's first write is refused by it
  and follows up exactly as any refused write does: presence read, then a follow-up at its own minute's end.
- **A task already holds the name.** This is a builder continuation, or a wake due in that minute. Every such
  task is due no earlier than the follow-up, so the write joins it (`late_follow_up` `deduped`) and no
  extra task is created.

Visible, unknown, stale, `no_entry` and errored presence answers keep the 15 s `-late-` slot, byte for byte.
So do Ends, Finish landings, native ready, settlement and `wake_key` wakes.

**Kill switch:** `CONVERSATIONS_V3_LATE_FOLLOW_UP_MINUTE_NAME=off`, read per call. It restores the `-late-`
name.

## Correctness

The surviving passes run at the same seconds and see the same store. A write landing just after the merged
follow-up has run is grouped by the next follow-up or continuation, within a minute, as the W2D contract
already allows for hidden owners. Two tests in `tests/unit/test_reliability_experiment_instant_live_text.py`
cover this:

- `test_hidden_speech_buys_one_pass_a_minute_instead_of_two`: the merged schedule is a subset of today's, with
  the same due seconds and payloads.
- `test_dropping_the_duplicate_minute_pass_leaves_the_built_cards_identical`: replays the builder on a
  would-skip timeline with and without the duplicate pass. The duplicate pass is one that had work
  (`committed`). The cards are identical at the next follow-up and after the recording completes.

`deliveries_total` counts the merged follow-up as `name_class="minute"`, not `late`.

## Expected effect and readback

This is an estimate, because hidden follow-up creates are not counted on their own. Hidden owners account for
about 350k to 540k of the 912k follow-up tasks created per day. That bound comes from the 1.41M `would_skip`
answers out of 2.33M presence decisions, with the 60 s slot deduplicating more than the 15 s one. Removing
those passes saves about 18 to 33M reads/day, roughly $4 to $8/day at the reconcile origin's effective $/read,
plus their share of backend-sync request time.

| What to watch | Expected change |
| --- | --- |
| `omi_firestore_billed_reads_by_origin_total{origin="http:/v1/conversations-v3/reconcile"}` | Falls from 139.8M/day |
| `omi_conversations_v3_wakes_total{source="late_follow_up",result="deduped"}` | Rises |
| `omi_conversations_v3_wakes_total{source="speech_write",result="created"}` | Falls |
| `omi_conversations_v3_deliveries_total{name_class="late"}` | Falls |
| `omi_conversations_v3_live_pending_age_seconds` | Unchanged |
