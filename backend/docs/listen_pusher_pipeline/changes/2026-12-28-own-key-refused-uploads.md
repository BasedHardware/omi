# A refused own key shows the conversation without notes

An uploaded transcript that carries the person's own provider keys gets its notes in the request. When the provider
refused the key, the stored row was deleted, so the conversation was only on the Mac, and the next upload ran, failed
and was deleted again.

- **Shown with its text:** on `byok_quota`, `byok_invalid_key`, `byok_rate_limit` and `byok_route_unavailable` the
  conversation is `completed` without a summary, also when the refusal comes after the response wait. The new optional
  field `own_key_refusal` has the reason. Released clients ignore it and open the card as one without a summary.
  Lists keep the first words as its title, so Home shows it as `ready` and not as noise.
- **Notes later, by themselves:** the client still gets the typed 429 and sends the upload again. Once the key works,
  the notes are written on the same conversation.
- **One pause per account:** the other uploads are shown without a run. One upload tries again after a growing pause.
  Written notes or different keys end it.
- **Nothing derived, nothing on Omi's keys:** no memories, tasks, notifications or merges before the notes exist, also
  no merge started by the person. A repeat or "Generate Summary" without the person's keys gets the typed 429 until seven
  days after the last signal from their computer. After that the account's Omi plan decides, as for every Omi account.
- **A delete wins:** a recording deleted while the provider refuses the key is not shown again.

The status and `detail` of the answers are unchanged; `Retry-After` is new. The developer API is unchanged. There is no
flag or backfill. Operation: [runbook](../../runbooks/byok-provider-failures.md#uploaded-transcripts-without-notes).
Tests: `test_from_segments_durable_handoff.py`, `test_merge_validation.py`, `test_conversation_merge_jobs.py`.
