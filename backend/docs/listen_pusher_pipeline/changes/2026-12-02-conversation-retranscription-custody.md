# Owner-scoped conversation re-transcription

**What changed.** The operator re-transcribes retained audio and rebuilds only the planned conversations. Newly recognized words that overlap a retained stored segment are dropped, so speech preserved across an audio gap is not duplicated. Undo checks recurring-voice authority in the same Firestore transaction before it writes saved transcript segments, so a revoked or opted-out voice link stays removed.

**Why.** This repairs transcripts after a transcription fix while preserving source custody, owner choices, and current privacy decisions. Re-derive may consume the combined stored and new speech for outlines and notes, so overlapping copies would corrupt rebuilt content.

**Rollout and gates.** This is an operator-only path; it does not change serving behavior or require a deploy. `plan` is read-only. Production writes remain gated by `CONVERSATION_RETRANSCRIBE_APPLY=conversation-retranscribe-v1`, the `prod-operator` tier, owner consent, matching plan and candidate digests, and both builder leases. Each production run requires owner approval for its owner and window; no production redo was performed for this change.

**Verification.** Synthetic `StrictFirestore` coverage exercises undo after recurring-voice revocation, and the retained-gap fixture verifies that newly transcribed speech starts after the preserved segment. No production data is used by these tests. See [PR #26688](https://github.com/BasedHardware/omi/pull/26688) and the [operator runbook](../../runbooks/conversation-retranscribe.md).
