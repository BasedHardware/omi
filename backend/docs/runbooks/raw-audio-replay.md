# Raw audio replay: can the original replace the PCM copy?

Listen stores each capture as it arrived in `raw-live/`. Pusher also stores the decoded PCM in `chunks/`.
`scripts/raw_audio_replay.py` measures what playback and batch transcription would lose without `chunks/`.
**Today the original cannot replace the copy for every recording.** The cases are listed below. Do not stop,
shorten or delete the `chunks/` write on the strength of this tool alone.

## Run it

Run with the environment of the service whose readers you are testing: the tool uses that service's storage,
encryption and reader switches. It needs read access only; give it a read-only credential.

```bash
cd backend
python scripts/raw_audio_replay.py conversations.jsonl   # or - for stdin
```

Each input line is `{"uid": "...", "conversation_id": "..."}`. Keep that file private and out of the repository.
The report contains no owner, conversation, path, time or audio.

| Exit | Meaning |
|---|---|
| 0 | Every arm was identical, sample for sample |
| 1 | At least one difference; read the rows |
| 2 | Incomplete: a budget, a read error, a deleted or over-long conversation. Not evidence of anything |

Every request is charged before it is sent: `--max-lists`, `--max-objects`, `--max-bytes`, `--max-documents`,
`--max-seconds`. The first refusal stops the run, and the conversation in progress is dropped rather than
reported as missing audio. The arms share one snapshot, so each object is downloaded once. The storage client
given to the readers has no write method.

## Read the report

There is one row per hidden set, surface (`playback`, `batch`), codec and gap state.

- `chunks`: only `chunks/` is hidden. Pusher writes its own PCM packs to `raw-live/` too, so this arm can look
  complete while the original is unreadable.
- `chunks_and_pusher_packs`: only Listen's originals remain. **This arm answers the question.**

`missing` and `extra` count samples present on one side only. `different` counts samples that differ at the same
time. `shifted` counts audio that matches at another offset (up to 50 ms, see `max_shift_samples`). `degraded`
counts audio whose error is over one percent of its energy. `changed_units` counts playback parts or batch units
with an edge more than 1 ms away. `pack_exclusions` names why the reader refused originals.

"Today" is what readers build now, including any raw pack that fills time `chunks/` does not cover. It is not
ground truth: a defect in today's reader shows up as a difference too.

## Where the original cannot replace the PCM copy

The original is absent or refused:

1. **No original was written.** Offline sync uploads, record gap fill, merged conversations, audio staged behind a
   cap, and recordings older than the as-captured archive exist only in `chunks/`.
2. **Multi-channel captures.** Each channel is its own pack and readers refuse them (`layout`, `channels`). Only
   Pusher's mix is playable.
3. **AAC and LC3.** Python readers refuse the codec (`codec`). Go playback reads ADTS AAC behind a switch.
4. **Audio captured before a conversation existed.** Those packs are stored as `unlinked`, outside the prefix a
   conversation lists.
5. **Arrival-time clocks** (`arrival_clock`): the pack cannot be placed on the capture timeline.
6. **A pack with gaps and no single, matching custody manifest** (`missing_manifest`, `ambiguous_manifest`,
   `invalid`), including overlapping frames. Batch refuses these today even with
   the copy, unless the copy also covers the time inside the gaps.
7. **Archive reads or gapped packs switched off**, by `AUDIO_ARCHIVE_READ_ENABLED` or `RAW_LIVE_GAPPED_PACKS_ENABLED`.

The original is readable but not the same:

8. **Opus.** The live decoder runs for the whole session; a pack starts a new one. Positions match, but samples
   after each pack boundary differ. Anything that compares PCM bytes or a `pcm_sha256` across the two disagrees.
9. **Captures that are not 16 kHz.** Resampling a pack is not the same as resampling a chunk, and an upsampled
   pack ends one sample early. Playback also reads a `.batch.bin` copy as 16 kHz whatever its stored rate, so
   there the original is right and today's copy is wrong.
10. **Clocks that disagree.** After a reconnect or clock correction, the pack and the copy can sit at different
    times. Audio shifts, and playback parts and batch units split elsewhere.
11. **Silence Pusher drops.** The original keeps all-zero runs that the copy omits, so there is extra audio.
12. **The playback wall clock.** `v2_playback_start` is stored only on `chunks/` metadata.

Something else depends on the `chunks/` path:

13. **Stored references.** Existing `audio_files` fingerprints and staged batch manifests name `chunks/` objects.
    They fail instead of falling back, so already stored copies must stay.
14. **Go sync coverage** reads only 16 kHz Opus and PCM16 originals. It refuses FLAC, PCM8, other Opus rates and
    gapped packs with undecodable packets.
15. **Go playback** retries the whole recording when one gapped pack lacks its manifest; Python skips that pack.
16. **WAL release and data export.** `record_retained_ack.py`, `record_wal_packet_diff.py` and the DSAR export
    read `chunks/` references.

The tool measures cases 1 to 11 through the Python readers. Cases 12 to 16 come from reading the code; the tool
does not run the Go readers or those consumers. Check them again before any writer change.

## The earlier switch and its "fidelity repair"

`AUDIO_ARCHIVE_STOP_PCM_ENABLED` and `_PERCENT` skipped the PCM write for packs proven equal to it. They were
removed on 2026-11-30 without being ramped. A [2026-11-02 note](../listen_pusher_pipeline/changes/2026-11-02-raw-read-counter.md)
says "its fidelity repair is separate" but does not name it. From the history of that week, it is the framed
custody work: a frame table with exact native sample positions, so a pack reproduces the PCM.

- **Readers: closed.** They use exact frame positions, whole-stream resampling and bounded manifests, and later
  learned to read gapped packs without a frame schema.
- **Writer: open.** `AUDIO_CUSTODY_FRAMED_PERCENT` still defaults to 0, so new packs declare no frame schema
  unless a deployment sets it.
- **Opus: cannot close this way.** Case 8 remains with a perfect frame table.

## The batch fix this found

When earlier coverage owned part of a continuous pack, batch placed the whole pack at the trimmed start. That
repeated the covered audio and moved the rest late. Playback cut the pack correctly, but refused an upsampled
tail that ended one sample early. Both now keep exactly the uncovered samples.
See the [change note](../listen_pusher_pipeline/changes/2026-12-23-raw-audio-replay.md).

`RAW_PACK_FRAGMENT_CUT_ENABLED=false` restores the old behaviour. Units already staged keep their offsets.

```promql
sum by (outcome) (increase(omi_audio_raw_fragment_cuts_total[1h]))
```

`cut` is the new path. `whole_pack` is the old one and stays at zero while the switch is on.
