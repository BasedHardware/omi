# Give one owner the locked-closure allowance without a deploy

One long recording can own more than a thousand short closed cards. The builder then needs more rows than its bound allows
and parks, so none of the owner's newer recordings appear. The [locked-closure allowance](2026-11-26-v3-locked-closure-allowance.md)
clears this, but each new owner needed a new secret version, a PR and a roll of four services.

The runtime cohort `v3-locked-closure` now grants the same allowance. It defaults to empty, so nothing changes until an
owner is added. The secret list keeps working. The daily cap, the batch cap and the kill switches apply to both. An
unreadable membership is a no: the owner parks as before. A pass that loaded with the allowance keeps its batch cap in its
save, even when the owner leaves the cohort in between.

The [builder runbook](../../runbooks/conversations-v3.md) has the steps.
[Synthetic checks](../../../tests/unit/test_conversations_v3_locked_closure_cohort.py) use the real loader and membership cache.
