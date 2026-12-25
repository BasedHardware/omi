# A silent conversation plays a recording it does not name

December 25, 2026. Follows `2026-12-25-card-sound.md`, which lends a conversation only the sound of recordings it
already names. Most silent conversations with saved sound of the same moment have it on a recording they do **not**
name: the live stream and the phone's copy of one time were planned apart, and the words came from one of them.

**Lend unnamed** (`utils/conversations/v3/card_sound.py`). A finished conversation that would play nothing of its
device may play up to three other recordings of it. Every point must hold; any doubt keeps the conversation silent:

- **Device.** Same account, device, source, lock state and protection level. Not imported, untrusted, quarantined,
  merged, discarded, erased or waiting for erasure. Every recording the conversation names is loaded.
- **Settled.** The recording is completed, with no words that still have to be placed and no upload custody.
- **Free.** No conversation, deletion or unplaced words hold the moment on any recording of the device around it.
- **Once.** The conversation does not already play the moment through another source of the same device.
- **Clock.** `utils/conversations/v3/shared_clock.py`: within five minutes of each lent part both transcripts hold at
  least two of the same eight-word phrases, and those lie at most 2 seconds apart. Stored clock fields are no proof:
  pairs of one device were usually a second apart and sometimes tens of seconds. Lines that a live recording took from
  the phone's copy carry the phone's clock and prove nothing.
- **Account.** Nothing from before the account was created, and nothing when that time can't be read.

**Claim.** The conversation claims on the recording exactly what it plays, in the commit that lends it, which also
checks that the recording has not changed. It does not name the recording: `v3_recording_ids` are the recordings that
gave it words, and speaker work, notifications and provenance read those. Playback, export, merge, refinement and
deletion work by claims and pieces.

**Deletion.** Deleting the conversation marks what it played as deleted on the recording, outside the time of living
neighbours, and erases the recording's sound once nobody else claims it, unless a legal hold covers it. Playback refuses
a deleted moment and a deleted or erased recording at once, and the next pass ends the loan. That pass also ends it when
the moment belongs to another conversation by now.

**Reads.** One query more for each finished silent conversation (one attempt, 5 seconds), at most three recordings in
full (3 seconds each) and one read of the account's creation time. A failed or cut read lends nothing and takes nothing back.

**Not covered.** A conversation that plays some of its device's sound already; a recording that never finished; a pair
where one has no words; clocks more than 2 seconds apart, as nothing is moved to fit.

**Rollout.** Same switch, `CONVERSATIONS_V3_CARD_SOUND`: `off` stops both kinds of lending, and sound already lent
stays. There is no backfill, no transcription, no minutes, no push and no new summary.

**Metric.** Log line `event=v3_card_sound_unnamed outcome=...`: `lent`, or why not (`none`, `open`, `taken`, `silent`,
`clock`, `unplaced_words`, `custody`, `unusable`, `before_account`).
