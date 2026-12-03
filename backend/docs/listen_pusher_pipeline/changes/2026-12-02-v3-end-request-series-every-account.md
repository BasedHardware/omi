# 2026-12-02: End to title and End to summary, measured the same way for every account

## What changed

Measurement only. No account behaves differently, and no experiment is read or added.

- **End request log.** `POST /v1/conversations` (the app's End and the pendant double-tap) and a client's
  `POST /v1/conversations/{id}/finalize` keep the instant the request arrived at the server, for every
  account, in Redis: one small sorted set per account, the newest 32 instants, 12 hours
  (`utils/conversations/v3/end_requests.py`). Nothing in the product reads it.
- **Two stamps on the derived conversation row**, written the same way for every account:
  - `v3_first_title_at`: when the row first got a valid title, set once by the write that brings that title
    (builder commit, live title, notes write, on-open notes). A row that already had a title is not stamped
    afterwards.
  - `v3_end_requested_at`: the arrival of the End request that ended the conversation, set once by the
    summary pass's own settle write.
- **Series** (contract: [Conversations v3](../../listen_pusher_pipeline.mdx)):
  `omi_conversations_v3_end_request_to_summary_seconds`, `omi_conversations_v3_end_request_to_title_seconds`,
  their `_by_arm` twins, and `omi_conversations_v3_end_request_matches_total{result=matched|missing}`.
  They are added to the backend-sync and sync scrape rules.
- **The tap instant, for every account.** The app sends the instant the person asked for the End with every
  `POST /v1/conversations`, with every experiment off or on, in a header of its own, `X-Omi-End-Tapped-At`
  (seconds since the epoch on the phone's clock). The route reads it for every account, keeps it beside the
  arrival in the same Redis member, and the same settle write stamps it as `v3_end_tapped_at`. Series:
  `omi_conversations_v3_end_tap_to_request_seconds`, `omi_conversations_v3_end_tap_to_summary_seconds`,
  `omi_conversations_v3_end_tap_to_title_seconds`, their `_by_arm` twins, and
  `omi_conversations_v3_end_request_taps_total{result=accepted|absent|malformed|ahead|stale}`. With the End
  request series that is at most 382 series per instance on the same scrape rules.

## Why

A metric that judges an experiment has to be collected the same way with the experiment on and off. For a
user-ended conversation that was not so:

- the End instant was stored only for accounts with `end_open_conversation` (`v3_manual_cut_at`), and only
  an app with its own flag on sends the tap time, so other accounts had no End instant at all;
- `omi_conversations_v3_end_or_landing_to_summary_seconds` and `omi_conversations_v3_end_to_done_shown_seconds`
  start at the tap for those accounts and at the Finish stamp or the last speech for the rest;
- a title time existed only on rows whose title a notes write changed.

The arrival of the End request exists for every account and every app build, so it is the one start both
groups share. The existing series are unchanged, definitions included.

## The tap instant

The request leaves the phone some time after the tap, and how long depends on the app's experiments: without
`end_open_conversation` the request waits until the phone's file queue is drained, with it at most 2 s, and
`end_checkpoint` first waits up to 1.5 s for the pendant's closing packet. So the wait between tap and request
is itself something the experiments change, and a series that starts at the arrival cannot show it.

- The app takes the instant when the End is asked for, before any of those waits, and sends it whatever its
  experiments. It reads the value nowhere. `X-Omi-Ended-At`, the End time that `end_open_conversation` and
  `end_checkpoint` send and the server cuts at, is sent exactly as before; the tap has its own header because
  the presence of that End time switches app behaviour.
- The server accepts a tap only when it is plausible against the arrival of its own request: no more than
  5 s after the arrival (clock skew; the allowance the End time already has) and no more than 10 min before
  it (the waits above are seconds; ten minutes covers a slow file queue and is the oldest End time the server
  accepts). Anything else is dropped and counted (`malformed`, `ahead`, `stale`); the request is then kept as
  one without a tap. `omi_conversations_v3_end_tap_to_request_seconds` is observed in the route for an
  accepted tap; a tap slightly after the arrival counts as zero.
- The two other tap series are observed where the End request series are, by the same pass, for the same
  rows, only when the matched request carried a tap. The End request series are observed exactly as before.
- An app build from before the header sends none. Its requests are counted `absent`, its rows get no tap
  stamp, and only the End request series cover it; the tap reaches store users with the next app release.

No product code reads the header, the kept value or the stamp. A missing, malformed or implausible header
changes nothing but its count.

## How the request is found

The summary pass that stores a user-ended conversation's first summary looks for the earliest kept request
that arrived no earlier than 60 s before the conversation's last speech, no earlier than its first speech,
and no later than 10 min after its last speech. Earliest, because a retried or repeated End follows the one
the person pressed. The first-speech bound keeps the previous conversation's End out when two conversations
are ended within a minute. A conversation with no request in that window is counted as `missing` and is not
timed; `matched / (matched + missing)` is the coverage of the two histograms.

The summary instant is when the pass stored the summary, not when the pass ended, so work a pass does after
the summary (folders, memories, apps) is not in the number for any account. The title series is observed by
the same pass, from the row's title stamp: zero when the title was there before the request. A row titled
before this change has no title stamp and is left out of the title series.

## Not covered

- A conversation whose first summary is written when the user opens it (not by a summary pass) is not
  observed, as with `omi_conversations_v3_end_to_summary_seconds`.
- The tap of an app build from before the header, and of a client that ends through finalize by id (the
  desktop app): no tap is sent, so only the End request series cover them.
- The pendant's double-tap is timed from the moment the phone handled the button event, not from the press
  on the pendant.
- A request sent again by the app's own retry carries the same tap: the earliest arrival is the one matched,
  and the tap-to-request series takes one sample per request.
- Titles set by a user edit or a merge are not title stamps.

## Cost and rollback

One Redis round trip per End request and one per first summary of a user-ended conversation (a small share
of all conversations), each bounded at 0.25 s and best effort: a Redis fault leaves a conversation
unmeasured and changes nothing else. No Firestore read or write is added; both stamps ride writes that
happen anyway. The tap adds no Redis round trip and no Firestore read or write: it rides the same Redis
member and the same settle write. Rollback: revert the commit. The row fields and the Redis keys are read by
nothing and can stay; a reverted server ignores the header.
