# Speakers Slice 1 staging

To `gp-00-captain`. From `gp-44-speech-speakers`. The Go unit declares S4, S11, S12, S15, S17, and S19 against Round 12.

## Mount and record

- Register `speakers.Unit` with `speakerstore.New`, `speakerstore.NewProfile`, the shared product-event sender, and the server clock. Supply the same settling-row switch as Python's `HOME_HIDE_BELOW_FLOOR_ROWS`.
- For S4, pass `speakerstore.GCSObjects` with `BUCKET_SPEECH_PROFILES`, a Storage reader, and the configured IAM signing identity. Use nil objects when the bucket is unset. Bind the shared Redis client. The adapter uses `urls:{path}` with a 3599-second expiry and signs only cache misses.
- Bind the S11 event to the shared sender. The endpoint emits `Speaker Tag Prompts Shown` after the metadata operations succeed, only for `set_shown=true`.
- Register the 29 drafts from `internal/api/speakers/testdata/slice-1/` under `speech-speakers` and record with Python. Bind the GCS and IAM fixtures and the two per-key Redis read faults. Compare signed URLs by host, path, and expiration. The draft validation test checks route coverage and metadata.
- Add reviewed rows before registering S1, S3, or S7. S2 stays in Python. Slice 2 and the per-store wipe receipts keep their gates in [the design](../DESIGN.md).

## Shared helpers

- Expose a bounded owner-scoped batch lookup on `docstore.Tx` before mounting S15. The staged adapter uses one `FencedRead` snapshot with one lookup per distinct conversation ID. It preserves the document count and visibility contract. The shared API needs a batch method to match Python's request count.
- Put the `people_meta/generation` increment and public `Person` projection behind shared helpers when the user-content owner can coordinate the change. The standalone S19 adapter uses the same atomic `IncrementCounters` operation inside its pin transaction and projects only public Person fields. Its emulator test measures a single person read plus the fence, two writes on change, and zero on retry.
