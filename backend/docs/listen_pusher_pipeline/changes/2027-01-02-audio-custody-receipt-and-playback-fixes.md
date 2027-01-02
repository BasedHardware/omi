# Go audio custody receipts and playback repair

These changes are in `backend-go` only. There is no flag, schema or payload change.

## Custody receipts

`listend` queues the `audio_custody` receipt as soon as a pack is durable, before it relays
PCM to pusher. A relay failure can no longer hide stored audio and make the phone upload it
again. A receipt leaves the queue (`Delivered`) only after its `Send` succeeds.

The session repeats the producer check immediately before each send. Account deletion
(`ErrOwnerDeleting`) withholds every queued receipt and closes with 4005. Any other check failure
also sends nothing, because deletion cannot be ruled out. A later check on the same socket
may still release the receipt. Otherwise the phone keeps its WAL.

A relay failure still ends the socket without a drain, and the
[projection repair debt](../audio-custody-and-playback.md#durable-playback-projection-rebuild-debt) stays due.
A connected peer gets its receipts before the close. This also applies to any other close the
server starts. A peer that has already closed gets none and recovers from its WAL.

## Playback

These rules apply when Go builds the
[conversation playback artifact](../audio-custody-and-playback.md#conversation-playback-artifact).

- The timeline skips slices of 1–7 samples. Their length rounds to 0.000 seconds, which the
  manifest readers reject. The skip comes before the PCM size limit.
- A missing part fails every v2 build. Nothing is published or stamped. Python still skips
  the part in an eager build without source fingerprints.
- Before stamping an existing file, the worker checks that its manifest covers every part and window.
  If not, it renders again and replaces the audio, then the manifest. Files that already
  carry a stamp are not rechecked.

Tests and crash tables: `backend-go/internal/adapters/listenbatch/README.md`,
`backend-go/internal/stream/listen/README.md` and
`backend-go/internal/adapters/playbackworker/README.md`.
