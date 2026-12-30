# Batch replay fixtures

The session candidate uses the pinned preparation geometry, synthetic owner
facts and recorded recognition timelines from this package. The final-state
[report](REPLAY-REPORT.md) describes the comparator, measurements and corpus
coverage. `local.sh --go-aa` compares two independent Go session runs.

`TestTimelineClipsSpansAndTakesFaultOnce` verifies word and VAD placement and
shared one-shot recognizer faults.
