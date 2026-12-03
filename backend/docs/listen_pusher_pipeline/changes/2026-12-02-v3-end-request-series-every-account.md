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
  They are added to the backend-sync and sync scrape rules (at most 152 series per instance).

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
- The phone's tap time. The request leaves the phone after the tap (it may wait for the last audio file), so
  the series start slightly later than the tap, equally for every account.
- Titles set by a user edit or a merge are not title stamps.

## Cost and rollback

One Redis round trip per End request and one per first summary of a user-ended conversation (about 425 a
day across all accounts), each bounded at 0.25 s and best effort: a Redis fault leaves a conversation
unmeasured and changes nothing else. No Firestore read or write is added; both stamps ride writes that
happen anyway. Rollback: revert the commit. The two row fields and the Redis keys are read by nothing and
can stay.
