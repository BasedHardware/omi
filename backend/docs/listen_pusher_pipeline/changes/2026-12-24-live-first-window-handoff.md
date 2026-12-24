# Keep live audio visible when Go words arrive first

SCA-10894. An upload session can open before the first live window commits.
Its revision says nothing about which audio the phone sent. A recording with
words now waits for live bounds before paying for notes or registering batch
work. Custom speech owes no batch registration.

The [reconnect contract](../record-seal-and-scheduling.md#mobile-server-batch-reconnect-grace)
covers the producer's lease. Ten minutes allows ten nominal one-minute
windows before a lost session would stall notes. Each timeout
counts in `omi_record_live_audio_missing_total` and logs
`event=server_batch_finalization outcome=missing_first_window`. Reconcile
closed rows with received audio and missing bounds against retained chunks.
The timeout neither deletes audio nor schedules repair. A successful first
stamp preserves the original finish time. If retained chunks end before that
finish, the existing [tail check](../../../utils/batch_pipeline/record_barrier.py)
keeps the batch obligation pending.

## The race

After a Go upload moves a recording into processing or completion, the active
producer may stamp its first committed window if the first-frame mark exists,
both bounds are absent, the archive is open and the same finalization generation
is queued or leased. The stamp preserves the recording clocks and lifecycle.
A later pack cannot extend sealed bounds.

When words arrive first, the finalizer yields without spending an attempt or
running enrichment. After ten minutes from the first archive wait, the current
lease may close a still-missing window in a transaction with the recording.
A concurrent stamp wins a fresh registration check. If close wins, saved words
proceed to notes. Received audio with a closed archive and no bounds remains
identifiable for repair. A late first stamp is refused and earns no custody
receipt. Audio-only recovery retains its own recheck schedule.

No new switch. Roll out the finalizers first (`backend-sync`, pusher, backend), then
the listen writer. The new wait exists only in the finalizer: until it serves, an
old one still fails such a recording within seconds, as today. A new finalizer with
an old writer waits ten minutes and finishes from the saved words. Reverting the
writer restores the old refusal for unstamped windows. Historical repair is
separate. [Synthetic tests](../../../tests/unit/test_go_late_audio_finalization.py)
cover both race orders, replay, silent backfill, timeout and refusal fences.
