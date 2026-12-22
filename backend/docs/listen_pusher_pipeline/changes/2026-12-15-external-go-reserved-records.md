# Reserved live recordings under external Go Batch pins

SCA-8778 and SCA-9064. An ordinary sync upload could move an owner to
Go while the native recording drain still owed a separate live recording.
Both Python admission and ordered merge now apply the existing
[record custody checks](../batch-pipeline.md#protected-record-custody)
to valid external pins, including owners parked in `to_python` while sync
handback waits for another upload. Native processing preserves the pin,
epoch, handback cursor and sync receipt. Routing switches stay unchanged.

[Mixed-owner replay](../../../tests/unit/test_batch_go_external_record.py)
covers an open rollout and rollback to zero without another sync upload.
It checks one native projection after retry, a separate simulated Go
completion, and refusal after a competing claim, reseal or malformed marker.
[Ordinary sync tests](../../../tests/unit/test_batch_go_engine.py) cover
the admission and merge fences until sealed handback completes.
