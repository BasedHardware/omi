# Partial Record page custody

SCA-9687 adds [default-off page admission](../record-admission.md#partial-record-pages-on-workerd). The existing encrypted inventory plan and coverage cursor remain authoritative. Python retains unsupported pages, including provider evidence and lease recovery. Turn the page route off to stop new claims. Keep readers running through settlement.

Synthetic evidence lives in `test_go_partial_record.py`, `TestPartialRecordReplayThenCompleteReseal` and `TestPartialRecordPreservesTextUntilAuthoritativeFinish`.
