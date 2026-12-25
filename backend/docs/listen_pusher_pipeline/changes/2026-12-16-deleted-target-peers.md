## Deleted target with overlapping pending recordings

SCA-9374 found a builder repeatedly parking because a second recording met the deleted
target's time. Once the named head qualifies, the builder holds it and its completed
overlaps together on the existing lease. Unrelated seeds can proceed. Each held source
keeps its loader fence so a later copy brings the matching sources back into planning.
Deletion checks and closure budget rules are unchanged.

The existing `CONVERSATIONS_V3_HEAD_SET_ASIDE` switch controls rollback. Check the
[runbook](../../runbooks/conversations-v3.md) and verify a positive Home count after rollout.
Regression coverage lives in `tests/unit/test_conversations_v3_head_set_aside.py`.
