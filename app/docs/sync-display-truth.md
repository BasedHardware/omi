# Pending audio and disconnect display

`WalDerivedViews.pendingWorkAt` owns the pending WAL display inventory. The
standalone `pendingWorkRows` selector applies the same eligibility and device
copy folding for fixtures and the device card. Uploaded handles count until the
later of upload + 24 hours or last confirmed server wait + 5 minutes (inclusive
through the last whole second). The existing `OMI_CATCH_UP_STALE_HANDLE_OFF`
rollback restores legacy expiry behavior; it grants no audio custody rights.

The sheet, banner, On the Way WAL rows and Catching up WAL contribution read this
inventory. The owning SyncProvider notifies mounted consumers at the earliest
expiry deadline and cancels that timer on disposal. On the Way lists server-reported work separately because a server row
can describe the same audio without a WAL identity. Its duration is not added to
WAL day totals. The device tile shows the WAL amount while local work exists and
falls back to server-only work only when there is none; server-only work always
keeps its own On the Way section. The active banner remembers the audio its run set out to move;
its progress snapshot intentionally holds steady as uploads finish.

Expired handles remain uploaded in the custody ledger. On the Way offers Offline
Sync details under Needs attention, and Offline Sync labels the retained upload
Transcription unavailable. This also covers captures older than the server's
configurable backfill window without guessing that a job was rejected. Display
expiry never changes status, retries, file paths, retention, or deletion rights.
A recent pending response can restore the active display inventory.
When ready recordings coexist with expired uploads, both Offline Sync banners
keep the ready amount and Sync action; the expired recording retains its
unavailable row and details route.

A server-held upload is not waiting. When the job status answer is `processing`
with `reason_code: batch_unit_held`, every unit the server has not finished is
held there for good (it heard audio and no recognizer produced words), and the
answer never changes by itself. Reconciliation sets `Wal.serverHeld` (persisted
as `server_held`) and any other pending answer clears it; a terminal answer still
settles the recording through the normal paths. A held recording stays `uploaded`
with its job handle and its file, and it is asked about again no sooner than the
server's hint and `SyncJobPoller.heldPollInterval` (six hours). It leaves the
pending inventory above, the stalled-upload list and the sheet's "Uploaded files
awaiting results" count; "Audio files" still counts it. Its display state
(`Wal.syncDisplayState`) is `synced`, so Offline Sync lists it on the Synced tab
and not on the Pending tab. It is never called processed, because the server
made no conversation from it: its row, its files sheet and Recording Info read
"Transcription unavailable" (`transcriptionUnavailable`), and a recording block
shows that label when any of its files is held (`RecordingBlock.representative`).
While a held upload is kept and nothing is pending or stalled, the Offline Sync
card reads "No new recordings to sync" instead of "All recordings synced".
Deleting a synced recording that includes a held file names the server copy as
well as the kept conversations. The receipt long-poll (`ReceiptWaiter`) leaves
held jobs out, since the server never writes a receipt note for them; they stay
on the six-hour status poll.
The mark is display only: custody, deletion, retries and the backlog telemetry
never read it, and deleting the recording is still confirmed as deleting an
upload, because its server job goes too.

A phone recording the server last answered with the record wait
(`record_capture_pending`, `Wal.recordWaitCopy`) is a backup copy
of a conversation the server's own record holds. It is counted with the other
copies under "Backup copies of saved conversations", leaves "Waiting on this
phone", the Offline Sync headline, the device tile and On the Way, and is never
labelled Next or Queued. It is not called saved: the server has not proven the
copy adds nothing. Any other answer puts it back under waiting.

A phone recording is not waiting to sync while automatic upload is off.
`autoUploadOff()` (`utils/sync/auto_upload_gate.dart`) is the one answer the
upload coordinator and the pages both read: a custom transcription provider
first, then the Auto-Sync switch. While it names a reason, a phone-held
recording that was never attempted, or that a Sync tried and that is short of
the retry limit (its retry is an automatic upload, and the coordinator starts
none), reads "Automatic upload off" on Offline
Sync, the single-file page, On the Way and the device tile
(`AudioPipelineState.autoUploadOff`, ahead of "Waiting for internet"). The two
Offline Sync pages add one line naming the reason and the Sync action; On the
Way has no Sync action, so it drops its "Uploads by itself" line and shows only
the status; its footnote about failed recordings retrying in the background is
hidden whenever the gate names a reason. While a Sync runs (`autoUploadOffShown`), every surface goes back
to "Waiting to sync" and "Uploading": the recordings behind the current batch
are on their way. Audio still on the device reads "On your device" on both
Offline Sync pages while the gate is off; backup copies, on-device-only and
held recordings keep their own status. The Sync action and its confirmation are
unchanged. Diagnostics export carries the same answer as `transcription_mode`
and `automatic_upload`, never the provider name or a key.

While an own provider or on-device transcription is selected, every recording without a
yes waits. With automatic upload on, a recording made while the user's own transcription
provider was selected still waits for a Sync (`OwnProviderHold`). It gets its mark
(`Wal.ownProviderAt`) when it is saved on the phone. The phone keeps the periods of
that choice (`OwnProviderPeriods`) over sign-out and account changes; they decide
the mark, and they alone decide for rows saved before marks existed. A period without
an end covers every recording whatever its date, and an end in the future counts as
over when the app notices it, because a phone clock can be corrected. A pendant clock
can be wrong: once the pendant was seen empty after the last period, what it sends
is Omi's whatever its date; before that, only sound dated more than a day after the
period is. A period that began before marks existed covers all rows without one. The
question names recordings, and a yes approves exactly those (`Wal.syncApproval`), also
after a restart, until sign-out; no other action approves anything. A Sync also asks
about pendant sound kept for on-device transcription, with neutral words. A yes takes
what is on the pendant for two hours, until the app restarts. Cancel keeps back only these recordings while Omi
is selected. They read
"Automatic upload off" in the status only when nothing else is pending. The server
takes recordings for 60 days; after that they stay on the phone. A new phone or a
reinstall knows neither marks nor periods.

Drops are non-manual disconnect rows in the observed seven-day window, including
rows whose reconnect time is still unknown. Only completed non-manual disconnects
contribute reconnect latency. Audio-recovery stamps and failed connect attempts
are different events. UI and diagnostics export use the same drop predicate, including when no native
window anchor is available. Lifetime reconnections stay in the separate footer.
When the native anchor is absent, support exports preserve `counters_since` as
null for both counters and count retained rows in the rolling seven-day window.
The historical native lifetime counter counts reconnections; the footer now says
reconnections explicitly. Previously missed lifetime reconnects and evicted
history cannot be reconstructed. Both native histories now retain up to 1024 rows
within seven days; extreme event storms can still reach this bounded cap.

Native reconnect history persists the event's timestamp separately from the audio
outage marker. The latter can legitimately predate a disconnect after a process
restart. Connection history survives restart and retires with device-health
identity data. Persisted connection evidence also participates in existing foreground and
failed-connect retry guards; manual-disconnect and pairing-loss blocks still win.
Audio-outage attribution is unchanged.

Follow-up: the backend pending-conversation projection has no general capture-age
bound (its optional Home projection uses its own deadlines). Server-only rows can
remain old until their backend owner settles them. This change does not alter
backend projections, read production account data, or establish pendant-device
acceptance.

## Review and serialization evidence

The panel review also covers the legacy SyncPage banner, automatic deadline
notifications, absent diagnostics-window anchors, future-row export parity,
stalled-only details reachability, and preservation of retry actions for other
recordings. The render fixtures use a current clock and inject both server
loaders; every capture is synthetic.

The native ring remains bounded, but rewriting a larger retained array has a
cost. [Dated host serialization evidence](evidence/2026-11-17-sync-ring-serialization.json)
records synthetic 500-row and 4096-row cases through the production retention
helper, binary-plist serialization and isolated UserDefaults writes. Reproduce:

```sh
swiftc -parse-as-library app/ios/Runner/Ble/OmiBleEnergyPolicy.swift \
  app/ios/test/ble_history_ring_benchmark.swift -o ./ble-ring-benchmark
./ble-ring-benchmark "$(hostname -s)"
```

This is macOS host evidence; iPhone and Android event-loop latency under a full
ring is not measured. Keep that limitation separate from the passing correctness
checks and the bounded storage representation.

## Offline Sync entry

Device Settings and the device-recording links in On the Way and Activity share
one entry check. A disconnected wearable gets connect guidance. Connected
devices with an unresolved storage check can retry. A readable storage response
enables the existing Sync or Auto Sync route. A completed GATT discovery with
no storage characteristic can identify unsupported hardware.

The device provider shares an in-flight storage check and retires its result on
disconnect, device replacement, or account reset. Phone-local links still open
Offline Sync when unrelated device recordings are waiting.

- Verify connect guidance from Settings and device-recording links with a paired
  CV1 disconnected.
- Verify unresolved, retry, supported and confirmed unsupported states with
  connected-device fixtures.
- Verify phone-local access with pending wearable work and review English and
  German copy alongside the localization consistency check.
