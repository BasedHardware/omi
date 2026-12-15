# Reserved live recordings under external Go Batch pins

SCA-8778 and SCA-9064. An ordinary sync upload could move an owner to
Go while the native recording drain still owed a separate live recording.
Both Python admission and ordered merge now apply the existing
[record custody checks](../batch-pipeline.md#protected-record-custody)
to valid external pins. The pin, epoch, sync receipt and native routing
switches stay unchanged.

[Mixed-owner replay](../../../tests/unit/test_batch_go_external_record.py)
covers an open rollout and rollback to zero without another sync upload.
It checks one native projection after retry, a separate simulated Go
completion, and refusal after a competing claim, reseal or reverse seal.
