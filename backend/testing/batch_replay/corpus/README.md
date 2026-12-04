# Batch replay corpus

Each `S/`, `C/`, `F/` or `D/` JSON file is one version-1 case. Start with
`manifest.json`, which pins the exact bytes of each case and local timeline.
`../case-map.json` maps case names to B01–B29. Run the following from `backend/`.

```sh
python -m testing.batch_replay.corpus.build --check
```

The case contains a virtual epoch, literal admission policy and flags, synthetic
owner/funding records, PCM recipes, upload metadata, a recognizer timeline key,
and ordered steps. Audio references are shared by upload receipts. Upload and
conversation refs are stable within a case and owner IDs are unique across
cases. When an upload is repeated, reuse its original bytes and metadata.
Offsets such as `+121s` are relative to the case epoch. A `drain` runs eligible
work to quiescence. A `checkpoint` observes strict output at that point.

`fixtures.audio.pcm_chunks` yields 16 kHz mono PCM16LE. The SHA-256 is over
unwrapped sample bytes. `public_libri` repeats the checked-in public
three-speaker sample padded to 35 seconds. Its `seed` is the number of leading
samples trimmed from each repeat. `silence` emits zero-valued samples.
The source recording's Parakeet words are pinned from the local lab cassette.
Its segment envelopes supply replay VAD spans. Silence has zero spans. Replay
does not contact a recognizer. `TimelineRecognizer.recognize` returns unit-relative
clocks and a deterministic scripted fault. One-shot faults fire on the first
request overlapping the named upload-clock interval.

The S tier follows the 12-case comparator seed roster. A driver's ability to
run a scenario depends on its implemented actions and ports. A driver should
report an unsupported action as insufficient evidence.
