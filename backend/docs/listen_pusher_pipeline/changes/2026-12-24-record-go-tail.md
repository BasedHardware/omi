# A record may leave its end to Go Batch

A Python record is admitted only when its own audio reaches the conversation's `finished_at`. Go Batch takes late
phone audio and moves `finished_at` to the end of that audio, which Python never receives. Such a record waited
forever.

Now `admit_recording` asks workerd (`POST /internal/batch/session-pieces`) what became of the missing end, at most
once per attempt, and admits its own audio without it only when all of this holds
(`utils/batch_pipeline/go_tail.py`):

- the pieces cover the whole time from Python's last sample to `finished_at`, give or take the one second to which
  a phone file is timed;
- every piece is `text`, `silence` or `no_words`. `speech_no_text` waits: Go measured speech and got no words;
- no piece holds audio that Python holds too. Python would recognize and bill it again, and its projection would
  replace Go's lines there;
- the pieces have been the same for two hours, and two hours have passed since `finished_at` and since the last
  audio Go accepted. The drain keeps `record_go_tail` (`digest`, `since`) on the pending job for this.

Anything else, no answer included, waits as before with the same retry times. An older workerd without the route
answers 404 and every such record waits, so deploy workerd first.

Only recordings begun since `RECORD_GO_TAIL_FROM` ask. `RECORD_GO_TAIL_SINCE` moves that time or stops the rule.
Go's words for the end are already in the conversation, and the record's projection replaces only lines inside its
own units.

`omi_batch_record_go_tail_attempts_total{outcome}` counts attempts: `handled`, or why the record waits: `recent`
(two hours not over), `working`, `failed`, `unknown`, `speech_no_text`, `hole`, `overlap`, `too_many`, `gone`, `short`,
`unavailable`. `omi_batch_record_go_tail_seconds_total{state}` counts the seconds left to Go. `silence` and
`no_words` are audio that got no text.
