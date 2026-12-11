# Speakers Slice 1 handoff to Captain

Round 13 already includes the six reviewed handlers from b8097fa871. Keep
S4 status, S11 shown, S12 dismiss, S15 ignored voices, S17 settings and S19 pin
unmounted pending [wiring and recording](../../speech-speakers/requests/slice-1-staging.md).
At origin/main 9c0b5cd8a669, S1, S3 and S7 still await reviewed rows. S2 and
all Slice 2 routes remain in Python.

- Wire the fenced store, clock, settling flag, read-only profile objects, Redis
  and post-commit event sender. S4 signs each sample on cache miss and retains
  only the count. S11 scans recent conversations even for an empty prompt list.
- Record the 29 drafts against Python. S15 still needs a shared fenced batch
  lookup for request-count parity. Retain the [design](../../speech-speakers/DESIGN.md)
  wipe gates before rollout.
- Emulator tests cover marker-first refusal and the opposite ordering. Once
  the transaction reads the marker, the emulator aborts a competing marker
  write. After the marker commits, retries return 403 without further writes.
