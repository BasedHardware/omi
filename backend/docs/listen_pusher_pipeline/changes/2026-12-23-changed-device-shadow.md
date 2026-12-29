# Count what the server holds from uploads refused for a changed device id (SCA-9435)

A phone's device id could change after a re-sign or an OS update. Recordings made under the old id then get
409 `record_capture_conflict`, branch `owner_context_mismatch`, on every retry. This measures those files. It
accepts none of them.

`RECORD_WAL_DEVICE_SHADOW_ENABLED` (`ops_kill`, default on) runs `record_wal_device_shadow` on uploads over
1 hour old when the device id is the only mismatch: same account, target conversation, source and platform,
the conversation's stored `recording_origin_id` equal to the id the phone sent, a session binding under this
account, the shared `record_wal_rollover.lifecycle_blocked` guard, current privacy authority, and a closed
record whose units are all committed.

It compares packet hashes with the record's admitted live packets. It never uses timestamps alone or sound
likeness. It always reads every live pack of the record, unlike the phone's own answer, which stops once the packs near
the file prove it. So `none` never means a pack was left unread: a read that hits a limit is `over_limit`. **Even a full match keeps the 409 and the phone copy**: Android phones on one OS build shared an
id, so a shared platform cannot prove one phone. Nothing is archived, appended, filled, settled or retried.

## Reading it

- `omi_record_wal_handoff_device_shadow_total{result,session,seen}`. `full`, `partial` and `none` are answers.
  `no_live_packets`, `unsupported` and `not_attested` mean there was nothing exact to compare. `skip_*` names
  the check that stopped it. `authority_refused`, `over_limit`, `timed_out`, `check_failed` and `skipped_busy`
  are errors.
- `session="rollover"` means the phone's id is bound to an earlier conversation of the same recording. Those
  files also need the [rollover identity rule](https://github.com/BasedHardware/omi/pull/29719).
- `omi_record_wal_handoff_device_shadow_audio_seconds_total{outcome,seen}`: `unmatched` is audio not proven to be
  on the server. It is an upper bound on missing audio.
- `omi_record_wal_handoff_device_shadow_detail_total{result,overlap,order,playback,seen}` describes the same compared
  files. Only `order` `exact` or `paused` with `playback="listed"` could ever be confirmed.
  - `overlap`: frame times overlap in the live packs. `empty` is at a packet without audio, stamped on arrival
    before [2026-12-18](2026-12-18-empty-archive-frame-clock.md); `audio` is between two packets with audio.
  - `order`: `exact` means the packets follow each other in the live packs with nothing between them.
    `paused` means the same for a file the comparison called `partial` or `none`: every packet is there exactly once, in
    order, but the live times show a pause. The comparison expects sound without a break, so it never matches these.
    `phone_extra`: the phone's file has packets the server lacks. This is the missing audio, and never held.
    `undecoded`: the only such packets are ones the server stored but could not decode.
    `server_extra`, or `broken` on a full match: every packet of the phone is there, but the server has more between
    them. Nothing on the phone would be lost, but it isn't counted as held, since the two captures differ.
  - `playback`: `listed` means the recording's `chunk_spans` cover every second of the file and the pieces they name
    are stored now. `missing`: the list lacks some seconds. `gone`: a listed piece isn't stored, so it would play as
    silence. `unknown`: the list has no spans. `error`: the check failed.
- `skip_not_ready` means the record was still transcribing or open. It and the errors count every attempt, because
  the next retry checks again.
- Other counts are comparisons, not people. A file is compared again after the coverage memo expires (6 hours by
  default).
- **For rates by distinct file, use only `seen="first"`** and leave out `playback="error"`. Phones offer the same file
  for weeks. `first` is a file's first answer in 35 days, whatever id or conversation session the phone sends.
  `repeat` is every later one. Only `full`, `partial` and `none` mark a file as answered: errors, every `skip_*`
  and `playback="error"` have their own `first` and `repeat`. An upload
  with several files has one answer for all of them, so it counts as `bundle` and marks no file. `-` means the check never started (`skipped_busy`) or
  Redis could not say.

## Overlapping frame times

One pack with overlapping frame times used to fail the whole comparison (`check_failed`, 92% of all results on
2026-12-24). This count now reads such a pack: packets still match only by hash and in order, and never across a break
in the live times. Playback and the paths that answer a phone keep refusing it.

Recordings held by Go never reach this path. `omi_record_wal_handoff_go_mismatch_total{cause="device"}` counts them.

## Bounds

One comparison per process with its own slot, so it cannot make a real upload's packet proof busy. At most
5 seconds, 48 MiB and 600 objects, plus about 25 Firestore reads and two per unit. It runs after
the refusal is decided, on links to the staged files, so the phone never waits for it. A comparison no worker starts
within 5 seconds is dropped (`timed_out`), with its links. A file whose packets all match adds one listing of the
recording's `chunks/` and `raw-live/` files. That listing reads one manifest at a time, stops at the same 5 seconds and
4096 entries, and isn't charged to the 48 MiB and 600 objects.

Read `paused` only where `overlap` isn't `audio`: there it can mean shifted packet times.

Set the switch to `false` to stop it. Tests: `tests/unit/test_record_wal_device_shadow.py`.
