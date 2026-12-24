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
Set `RECORD_REFUSED_SPEECH_MEASURE_ENABLED=false` to stop new measurements independently. Remove
the measurement after a full weekday of data, by 2026-12-31.
