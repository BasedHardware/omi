# Request: paid-lock heal before the lock check

To: `gp-00-captain` (route to whichever unit ports `utils/conversations/paid_lock_recovery.py`).
From: `gp-22-conversations-write`. **Hard prerequisite for slice 1**: no route R1-R5 (or any later
slice) mounts in Go until this port is merged and wired.

What: every route here validates with `_get_valid_conversation_by_id`
(`backend/routers/conversations.py:303-327`), which calls `paid_lock_recovery.heal_conversations`
(`:296-300`) before answering 402 for `is_locked`. Python can edit a row after healing it. Without the
heal, Go answers 402 for the same row, which is an unexplained parity case.

Ask: a port `Heal(call apix.Call, uid, conversationID string) (HealResult, error)` with its adapter
in the owning unit, wired in `cmd/apid`. `HealResult` is `Healed | NotEligible`. The port must meet
all three of these requirements:

1. **`RecoveryUnavailable` maps to 503, never 402.** Map it to a typed error the shell answers with
   503 and Python's detail, "Saved conversation access could not be restored. Please retry."
   (`_PaidLockRecoveryUnavailable`, `routers/conversations.py:291-293`). This covers an entitlement or
   allowance lookup failure (`paid_lock_recovery.py:29-36`) and a failed write (`:71-73`). A 402
   there would ask a paying user to buy again.
2. **Rows with `processing_deferred` are never healed** (`paid_lock_recovery.py:51`). The port
   re-reads the row and returns `NotEligible` for them. This unit also skips the call when the row it
   read has the flag set.
3. **The heal write runs under the legal-hold `external_write_fence(uid)`** (`paid_lock_recovery.py:62`).
   A held account or an in-progress destructive operation refuses the write, and the refusal surfaces
   as requirement 1's 503. The credits invalidation signal follows, fail-open (`:74-84`).

How this unit calls it: only when the row read in this unit's `Fenced` transaction is locked, never
inside that transaction (it may retry). After `Healed`, the edit runs in a new transaction and
re-reads the row before deciding, as Captain's answer specifies.
