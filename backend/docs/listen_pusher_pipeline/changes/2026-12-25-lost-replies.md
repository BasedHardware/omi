# A lost reply no longer leaves a claim without a holder

A call can reach Redis or Firestore, be carried out, and lose its reply. The caller then read "failed" and every
later caller read "someone else holds it" until the claim timed out.

- **Finalization claim.** The job row carries `lease_claim_id`, unique to one claim call, in Python and Go. When the
  client resends the claim's commit, the transaction finds its own id and returns the same `lease_epoch`; the claim is
  counted once. Before, the job waited for its 25 minute lease. See
  [Conversation lifecycle](../conversation-lifecycle.md).
- **Run locks in Redis.** `database/redis_claims.py` (Go: `redisx.Claim`) writes a value unique to the call and, after
  an error, sends the same `SET NX` once more and compares. Key names and lifetimes are unchanged.
- **Summary stream.** `utils/conversations/v3/summary.py` writes the notes in a background task and the response only
  reads from it. A reader who leaves no longer drops the notes or keeps the writer lease. See
  [Conversations v3](../conversations-v3.md).
- **Naming a speaker.** A lost write race answers `save_failed` (retry), not `stale_speaker` (select again), and a
  speaker question answers 503, not 409, so the app keeps the card. See
  [Speakers](../speakers.md).
- **Journal recordings on the GPU route.** A pull that fails after its claim gives every reservation back with its
  attempt. Only a recording whose stored fields cannot be read stays charged.
