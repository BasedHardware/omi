# Request: paid-lock heal before the lock check

To: `gp-00-captain` (route to whichever unit ports `utils/conversations/paid_lock_recovery.py`).
From: `gp-22-conversations-write`.

What: every route here validates with `_get_valid_conversation_by_id`
(`backend/routers/conversations.py:303-327`), which calls `paid_lock_recovery.heal_conversations`
(`:296-300`) before answering 402 for `is_locked`. A row Python heals is editable; Go without the heal
answers 402: an unexplained parity case.

Ask: a port `Heal(call apix.Call, owner, conversationID string) (unlocked bool, err error)` with its
adapter in the owning unit, wired in `cmd/apid`. This unit calls it only when the row it read in its
transaction is locked, then re-reads in a new transaction.
