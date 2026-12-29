# Erase an account's refused-speech sums

The account wipe and its recheck cover both duration fields for both phone groups in the
[refused-upload measurement](2026-12-24-refused-speech.md), even when measurement is off.
Other owners' stored fields remain intact. Each write caps the shared hashes at seven days
or the existing end of measurement, whichever comes first. It preserves any earlier expiry.
Untouched hashes retain their previous deadline.

A measurement takes a shared random generation before the privacy check. A wipe invalidates
it in the transaction that removes the fields. An older measurement can no longer add the
fields back. This can also skip an in-flight update to another owner's sums.

Older processes do not check the generation. Pause measurement with the existing
`RECORD_REFUSED_SPEECH_MEASURE_ENABLED` switch and drain old writers before relying on
the new check. Keep measurement paused if rolling back to an older writer.
