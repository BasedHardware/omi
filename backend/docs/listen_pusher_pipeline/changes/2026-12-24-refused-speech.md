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
## Accounts pinned to Go

The counters cover only accounts not pinned to Go. For pinned accounts, sample 5% of accounts and then 6% of
eligible files on Python-owned recordings. Go replay handles uploads with a Go fence on the recording or WAL
before sampling. This excludes changed-device refusals on Go-owned recordings because Go cannot establish which
intervals failed. These refusals appear in `sync_upload_decision` but contribute neither measured nor skipped
files. Do not extrapolate the measured share to all pinned refusals.

Each sampled file writes one `refused_speech_go` log line with outcome, phone id `same` or `changed`, and the seconds. A
measured file adds totals so far: distinct accounts, the largest one's share of the audio, the speech share, and its
standard error by account. The line holds no id, trace, text or audio; per-account sums stay in Redis for 30 days under
hashed keys.

`changed` means the phone's device id is the only mismatch; that upload is measured against its own recording. A file is
skipped as `unclear_go_held` if Go holds any conversation it is compared with. Limits and the off switch are shared.

`sync_upload_decision` also says `go_pinned` on both refusals, so request logs can give each group's hours. An early
answer that skips the full route must let `go_account_selected` accounts through.

Set `RECORD_REFUSED_SPEECH_MEASURE_ENABLED=false` to stop new measurements independently. Remove the measurement, the
log field and the switch by 2027-01-08.
