# Estimate speech coverage on refused uploads

[SCA-10811](https://github.com/BasedHardware/omi/pull/29757) samples 1% of content IDs after the
late recording-session mismatch has produced a 409. The phone retains custody. The worker uses
temporary hard links and local speech detection. It emits aggregate seconds, file outcomes and CPU
time. It never requests transcription or sends audio to a provider.

The app stamps the request when it sends it. Subtract the difference between that stamp and server
arrival from each file time before looking up recording generations and comparing committed intervals.
Skip missing or implausible clocks. Network delay or a clock change since capture can still affect the
estimate. Report speech within ten seconds of a covered edge separately.

Redis deduplicates content for 14 days and admits up to 3,000 samples per UTC day. Each sample has a
20-document budget across lineage, privacy, intakes, jobs and plan reads. Skip incomplete samples.

## Audio the server cannot match

A late upload of the right session and phone is refused with branch `audio_coverage_unproven` when its audio does not match
the units of the recording. The same 1% of files, at the final 409 only, is counted in
`omi_record_wal_handoff_refused_speech_unproven_{seconds,files}_total` with the same kinds of seconds, for every recording
Python holds, also of an account pinned to Go. A recording Go holds gets the same 409 and is not counted: `..._go_refusals_total`
shows it only as `branch="other"`, for the sampled accounts. An open coverage recovery is not final and is not counted, nor is
an upload whose audio was not compared because the server already took an original of this recording. An upload that names no
recording is skipped as `unclear_no_recording`.

As in the older count, "covered" means that the record has audio at that time, not that it is the same audio, and a sample is
one group of files. If the phone sends a file again in another group, the file can be sampled again.

The refusal is final one hour after the end of the uploaded audio. The recording may still be open then, and its audio that
is not in a unit yet counts as missing.

A recording is one unit up to its first pause over 30 seconds, and each pause starts another. With more than about ten units
the reads run out, and the sample is `many_units`, not `measured`. These are the recordings with the most holes, so read
`many_units` beside `measured`: the measured seconds leave them out.

The coverage check removes the staged files, so a sampled upload keeps hard links from before the check until its answer.
The links take the one measuring slot of the process for that time, so other samples there can be skipped as `busy`.
They are removed on every way out.

## Accounts pinned to Go

Pinned accounts are sampled by account, 5%, then 6% of their files, and counted apart in
`omi_record_wal_handoff_refused_speech_go_{seconds,files}_total`. `phone_id` is `same`, or `changed` when the device id is
the only mismatch; that upload is measured against its own recording. A file is skipped as `unclear_go_held` if Go holds
a neighboring conversation it is compared with. A recording Go holds itself never reaches the measurement:
`..._go_refusals_total{branch,held_by}` counts every late refusal of the sampled accounts, retries included, so that share
is known. Do not apply the measured share to those recordings: Go cannot say which of their audio failed.

Metrics and logs hold only totals over many files. At most every ten minutes, and only from ten accounts up, one
`refused_speech_go_totals` line gives the number of accounts, their audio, the largest one's share, the speech share and
its standard error by account. Per-account sums stay in Redis under hashed keys. They all end at 2027-01-09 00:00 UTC, as
does the count of pinned accounts; no update moves that time.

A failed count, log line or measurement is dropped. It never reaches the phone's answer. An early answer that skips the
full route must let `go_account_selected` accounts through. Limits and the off switch are shared.

Set `RECORD_REFUSED_SPEECH_MEASURE_ENABLED=false` to stop new measurements independently. Remove the measurement and the
switch by 2027-01-08.
