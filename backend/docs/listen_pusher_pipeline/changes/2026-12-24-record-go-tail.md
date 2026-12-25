# A record may leave its end to Go Batch

A Python record is admitted only when its own audio reaches the conversation's `finished_at`. Go Batch takes late
phone audio and moves `finished_at` to the end of that audio, which Python never receives. Such a record waited
forever.

Now `admit_recording` asks workerd (`POST /internal/batch/session-pieces`) what became of the missing end, at most
once per attempt, and admits its own audio without it only when all of this holds
(`utils/batch_pipeline/go_tail.py`):

- the pieces cover the whole time from Python's last sample to `finished_at`. Phone files are timed to the whole
  second, so gaps are allowed while they, less the overlaps between Go's pieces since, stay within one second. The
  sum of all gaps has no limit of its own: overlapping copies in Go could hide a real gap of up to a second each. The
  seconds passed over are counted as `state="gap"`;
- every piece is `text`, `silence` or `no_words`. `speech_no_text` waits: Go measured speech and got no words;
- no piece holds audio that Python holds too. Python would recognize and bill it again, and its projection would
  replace Go's lines there;
- the pieces have been the same for two hours, and two hours have passed since `finished_at` and since the last
  audio Go accepted. The drain keeps `record_go_tail` (`digest`, `since`) on the pending job for this.

Anything else, no answer included, waits with the same retry times as before. Comparing the pieces with Python's audio
needs that audio decoded, so a record refused there costs one download. The job then keeps the reason and what was
compared (`refused`, `proof`), and the record is not downloaded for this again until its audio, its end, Go's pieces
or `RULE` change. An older workerd without the route answers 404 and every such record waits, so deploy workerd first.

Only recordings begun since `RECORD_GO_TAIL_FROM` ask. `RECORD_GO_TAIL_SINCE` moves that time or stops the rule.
Go's words for the end are already in the conversation, and the record's projection replaces only lines inside its
own units.

`omi_batch_record_go_tail_attempts_total{outcome}` counts attempts, not records: a waiting record adds one on every
retry, about 96 a day, and `handled` counts again if the admission fails later. The outcome is `handled`, or why the
record waits: `recent` (two hours not over), `working`, `failed`, `unknown`, `speech_no_text`, `hole`, `overlap`,
`too_many`, `gone`, `short`, `unavailable`. `omi_batch_record_go_tail_seconds_total{state}` counts the seconds left to
Go. `silence` and `no_words` are audio that got no text, `gap` is time before or between Go's
pieces that nobody holds.
