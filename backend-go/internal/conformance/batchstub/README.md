# Batch replay adapters

The phase-one replay drives `batchunit.Service` on a real queue using recorded
recognizer results, synthetic owner facts and in-memory provider receipts.
Capture positions and the record clock follow the script. The product queue
still uses database time. This phase exercises queue admission, attempts,
funding release, results and erasure. It models a lost provider response as a
retry with a recoverable receipt. It exercises the ordered lane when the
recognizer cassette requests a delay. Exact lease expiry, virtual custody
expiry and out-of-order compute require the kernel replay path. Projection
and usage are outside the legacy service.

| Rule | Check |
| --- | --- |
| Timelines omit interior straddlers, clip spans, and take one-shot faults once across attempts. | `TestTimelineClipsSpansAndTakesFaultOnce` |
| Independent runs produce equivalent decisions at every S-tier checkpoint. | `../../../cmd/batchreplayd/local.sh --go-aa` |
