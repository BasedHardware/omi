# Locked pendant capture on the phone

The existing `locked_uplink_park` rule admits an Omi Opus stream only with pendant ring
custody, automatic sync and an accepting safety copy. During that park the native batch writer
can take the stream before Flutter delivery. It keeps the subscription, uses the same capture
mute policy and seals framed files at 150 seconds, after 30 seconds without packets, at disconnect
or on handback. A failed native write returns the original packet to the Dart route.

This is a narrow exception to the phone ledger's single uploader rule. Only the native writer
can submit a sealed parked file before adoption. The phone ledger remains the sole poller and
retention owner. Each cut gets a unique marker and a recording owner stamp before its first frame.
Native attempts the [existing sync upload](../sync-and-recovery.md#offline-upload-status-ownership)
with the recording session and keeps the original. A job ID and matching SHA-256 let intake publish
an uploaded row. No verifiable job means the ordinary WAL drain takes over. Active native files
wait for handback, and missing or foreign owner stamps stay unclaimed.

Set `native_locked_bg_park_off` to true to use Dart bursts on the next park. The parent rule
and its eligibility remain unchanged. No server change or flag activation is required here.
The phone tests exercise the handoff, failure and recovery cases. Measuring locked battery drain
and background scheduling still requires physical phones.
