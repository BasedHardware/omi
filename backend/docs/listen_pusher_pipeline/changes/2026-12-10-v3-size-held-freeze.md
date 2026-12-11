# 2026-12-10: a full recording no longer blocks its owner from the open window (#27655)

**What.** After #27859, 10 owners still parked on `document_too_large` with Firestore refusing a pending recording
itself (`by=firestore doc=recording pending=True`). In the account read in full, the head recording's stored
transcript (848 KB) and audio file list (168 KB) leave a few hundred bytes of the 1 MiB document, and three claims
are already on it. Every pass loads it through the lease's open window, plans a window for its unclaimed last
minutes, and the fourth claim cannot be written. The size quarantine set nothing aside, because the open window,
not the seed, reaches the recording. A held recording that a closure still loaded was also planned in full again.

**Change.** Under the existing `CONVERSATIONS_V3_SIZE_QUARANTINE` switch:

- A pending recording that Firestore names is set aside on its own, on any pass. The seed attribution for rows
  and settled sources is unchanged.
- A held recording that any builder load still reaches is planned from the lines its claims already own
  (`conversations_v3.freeze_size_held`). Its other speech stays in the recording and stays owed. The commit changes
  only its claims, and only as the rows it already feeds change. A held recording no claim owns is not planned.

Nothing is deleted or rewritten: the held recording keeps its transcript, audio files and `v3_pending`. Every
24 hours the hold lapses and the recording is tried in full again. A still-full one is set aside again on that
attempt.

**Contract.** [Size quarantine](../../runbooks/conversations-v3.md) in the v3 runbook.
**Signals.** `event=v3_size_held_frozen recordings= owed_lines=`, `reconciles_total{outcome="size_quarantined"}`.
**Rollback.** `CONVERSATIONS_V3_SIZE_QUARANTINE=off` on the sync builders restores head-of-line retries and ignores
the stored holds; or revert.

**Not covered.** The held recording's unclaimed speech reaches Home only once the recording's own document has
room: multipart storage for recording transcripts (SCA-5779) is the follow-up.
