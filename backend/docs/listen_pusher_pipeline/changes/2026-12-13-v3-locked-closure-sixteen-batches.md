# Locked-closure saves may take 16 batches in production (2026-12-13)

`CONVERSATIONS_V3_LOCKED_MAX_BATCHES` goes from 6 to 16 on the four services that load a v3 closure (`backend`,
`backend-integration`, `backend-sync`, `backend-sync-backfill`). The code default stays 6, and the limit still applies only
to accounts on the locked-closure list. Contract: [`../conversations-v3.md`](../conversations-v3.md); ceiling, limits on
the list and way back: [`../../runbooks/conversations-v3.md`](../../runbooks/conversations-v3.md).

## Why

A listed account's closure can fit the load and still not be saved. The save splits on the size of the stored rows (2 MiB
a batch), which the load cannot see, so about 1,200 rows can need 10 batches or more. At 6 the builder planned, parked without
writing and repeated that on each retry, and everything the account recorded stayed owed.

## What was checked

- **A save that stops halfway** (after its eighth batch). What is stored is whole conversations with their claims, every
  recording stays owed, and the next pass finishes to the same conversations an unbroken save gives. Covered: a dead
  process, a lease that ran out and was taken by another pass, a new recording and new speech on a loaded recording
  arriving between two batches, and the limit set back to 6 at that point (parks, writes nothing, resumes at 16).
  Emulator, through the whole builder: `tests/integration/test_conversations_v3_locked_save_interrupted_firestore.py`.
  Strict in-memory commit: `tests/unit/test_conversations_v3_locked_save.py`.
- **Time.** One pass at 10 to 14 batches took 17 to 74 s on a loopback emulator, most of it in the save. The lease (240 s) is
  renewed before every batch after the first.
- **Opening a conversation.** Home and the conversation itself never run the builder in the request. The summary stream
  of a conversation the builder still owes waits for it 8 s at most, whatever the save takes, and then answers from what
  is stored while the save goes on. The unit test above holds a save at batch 8 and asserts the answer arrives.
- **Reads.** At most about 166k per attempt and 3.3M per listed account per day (4.1M if every stored row were new), up
  from 78k and 1.6M. Two listed accounts fit under 10M a day; the flag's ramp now says so.

## Rollback

Set the value to 6 on the four services and roll them. It is safe at any moment, halfway through a save included.
