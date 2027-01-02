# Capture admission policy

The mobile capture controller and native audio sinks share one durable policy:
`capturePolicy` in Flutter preferences (`flutter.capturePolicy` natively).

```json
{"version":1,"revision":7,"muted":true}
```

`SharedPreferencesUtil.setCaptureMuted` is the only in-app mutation entry point.
It serializes durable writes and advances the revision for each user intent.
Mute denies Dart admission immediately and applies a process-scoped native deny
latch before persistence. Unmute persists first, then releases that latch; only
then does Dart admit capture. Native latches never authorize beyond the durable
policy. Failed writes leave the latch closed and errors propagate to the caller.
The returned future confirms preference persistence and native admission state,
not microphone shutdown or a native queue-drained acknowledgement.

The `com.omi/capture_policy` bridge accepts revisioned `setMuted` commands and
exposes `getRevision` so Flutter engine reconstruction retains the native revision
high-water mark. A process latch is not durable across OS process death; if
storage fails, that error must remain visible to the caller.

The ordinary device mute, phone pause and Stop, and explicit resume use this
authority. An explicit phone Start can unmute. Stop retires its callbacks,
seals accepted audio and restores the policy that preceded Start.

Dart callbacks carry the admitted revision. The native BLE writer checks the
same policy before admission and rechecks the revision at a deferred write.
The Android native background live path applies the same gate. A callback from
an older authorization cannot resume sending or writing after mute/unmute.

On supported pendants, Device Diagnostics records the requested mute bit, the
GATT readback when valid, and the phone timestamp of that readback. Compare
the event's connection epoch and time with nearby ring samples and their
decoded device capture timestamps. The export keeps the latest confirmed and
unconfirmed readback per device for the current app process, even after ring
activity fills the recent event log. A missing observation does not establish
the pendant's state.

The transition is conservative: absent canonical policy reads the OR of the two
old mute preferences. Dart initialization persists that value before deleting
legacy keys. A malformed or unsupported canonical policy denies capture. The
legacy fallback is an installation migration, never an alternative writable
policy; new application code cannot write the old keys.

A mute belongs to the phone, not to the account: `SharedPreferencesUtil.clear`
keeps it, with the pause windows, on sign-out, Use a Different Account and
account deletion (`recording_choices.dart`). Leaving during a phone recording
first returns to the policy that preceded it. A pendant that reports its own
mute still decides when it connects.

## Live sources

One source captures at a time: the pendant, the phone microphone, or an Omi
phone call. `CaptureController` owns the switch, so no caller can mix two
sources into one transcription socket.

- Home offers an explicit phone Start when the coordinator is free. A streaming
  or paused pendant, a pendant awaiting reconnect, and an Omi call each retain
  ownership. A pendant disconnect or the end of a call cannot start the mic.
- Finish stops and seals the phone recording before it processes the conversation.
  A returning pendant goes through ordinary coordinator admission.
- An Omi call (connecting, ringing, active) pauses a streaming pendant without
  touching the policy or its conversation; the pendant resumes when the call
  ends. A pendant the user paused stays paused.
- "Paused" is a claim about the pendant, so it needs the pendant's own answer on the
  link that is up now (`pausePending` is its negation). A failed read, a link that is
  down and a pause nobody confirmed all read as waiting for the device. The phone
  drops audio from the moment of the tap either way.
- Firmware without the mute (3.0.22 and earlier) stores audio only while no phone is
  connected. There "Paused" means: the link is up and this phone takes no audio from
  it. It ends with the link. Only a read on this link proves such firmware.
- On a new link the pendant's state is read before anything is written. Without a
  request of this person it is followed, so another phone's Pause or Resume stands.
- A Resume the pendant has not answered leaves the phone paused and waiting
  (`resumePending`), so nothing looks like recording over a muted pendant. It ends with
  the pendant's answer or with proof on this link that the firmware has no mute.
- A Pause the pendant could not hear is sent when it can. A Resume is sent to a pendant
  found muted for 10 minutes after the tap. After that, or when the pendant refused every
  retry, the request is dropped and a pendant still muted says Paused until the next tap,
  also on a link that never dropped.
- A Resume stops counting at once when this phone knows that the mute is not the one it was
  meant for: the pendant was last seen recording, had already taken a Resume, never took this
  phone's Pause, or somebody paused it on this phone since. Its age comes from the time since
  the phone started (`sinceBoot`), not from the date, and is not saved: after an app restart
  the tap is old. A second phone that resumes and pauses unseen in those minutes leaves no
  trace, so this phone's Resume wins there.
- Requests are saved per account and pendant (as a digest), through restarts and sign-out.
  A Pause by any account on this phone drops every account's Resume for that pendant.
- A request is tied to the account, pendant, link and request through the write. It is
  tried again after 2, 5, 15 and 30 seconds, then only on a new link or a tap.
- A phone pause mutes, releases the microphone and keeps the socket and the
  recording id; resume unmutes and restarts only the microphone, so the
  conversation continues.
- The shared mobile batch journal retains the same upload-consent rules for
  both sources, including existing files held for the user.

## Boundaries

This policy controls fresh audio entering mobile live transcription and local
recording. It does not erase or suppress recovery of previously captured audio.
Limitless flash drain transfers already-recorded pendant pages and must not
consume/ACK them while dropping bytes under a mobile mute gate. Mobile mute is
not a physical power-off command for independently recording hardware.

The existing CaptureSessionOwner remains responsible for session identity,
connection generations, foreground holds and capture's recovery requests.
Capture policy revision is durable user intent; it is not a second connection
or session generation. Recovery remains account-owned and may outlive capture.

## Verification

`app/test/fixtures/capture_policy.json` is parsed by Dart, Swift and Kotlin
production-policy tests. Real native batch writer tests exercise byte/file
admission, and the Dart capture replay exercises the actual controller, recorder
service, socket and WAL path with synthetic audio. These complement—not replace—
physical iOS/Android checks for suspension, process death and Bluetooth recovery.

Future OS-level stop acknowledgements should extend this policy boundary and
report requested versus applied revision. Preference persistence must never be
relabeled as proof that an OS microphone has stopped. Full recovery ownership
convergence remains described in `OWNERSHIP.md`.

## Tiered pendant uplink

Automatic silence pause is disabled under INV-CAP-1. Current firmware discards
sampled frames while connected with no audio subscriber, so a transcript deadline
cannot authorize cancelling the BLE subscription or closing the listen socket.
The timer is not armed and queued expiry events have no effects. Conversation
silence settings still reach the server for segmentation.

`uplinkSilencePaused` is retained only to recover historical #20837 state.
Startup clears that automatic mute through the serialized capture owner; a newer
explicit user pause clears the marker and remains authoritative. Foreground and
charge-start recovery of a historical marker still respect the sync fence.
Manual pendant pause and phone microphone pause keep their existing behavior.
A future pause needs an advertised, verified retention and drain capability; there
is no opt-in that bypasses that requirement on current firmware.

A committed, unmuted live pendant session must have connected transports or
active transport reconciliation whenever no sync scope is active. Resume
controls defer dispatch during a scope to avoid unnecessary work, but that gap
is not an admission guarantee: coalesced passes can raise another scope before
startup finishes. Every fenced socket/audio attempt records one coalesced
reconciliation demand. After scope drop and capture commit, it rechecks current
ownership and pause state, ensures the missing transports, and re-arms the
existing keepalive. A new scope re-fences the attempt and records demand again.
Reconciliation never writes policy, mints a session, or adds a retry timer.
Disposal or a newer paused/non-pendant state cancels admission.

Only the OS-granted periodic window raises a scope (2026-10-20 incident: a
pendant reconnect inside its own reconnect sync pass skipped capture for 4 h,
and a connected, unsubscribed legacy pendant discards audio). A pendant start
swallowed by a scope is replayed when the scope drops, every pass has a hard
time limit (10 min when fenced), and foreground resume starts a connected idle
pendant. Pendant audio that reaches the transport with no capture listener is
persisted to the safety WAL unless the policy is muted or a caller stopped the
pendant (`capture_live_recovery.dart`). Each skip, replay, orphan episode and
pass timeout emits `Capture Recovery Observed`.

The first successful charging observation inherits its connection's initial
resume gate. A connection admitted only for sync observes without resuming;
an authorized connection retains its charge edge even if another scope has
since started, and capture defers/reconciles the transport work above.

Periodic sync is a bounded backlog pass through RecordingTransferCoordinator.
It permits device discovery but fences live socket/audio starts, and expiration
cancels transfer work. iOS BGAppRefresh eligibility is opportunistic, with no hourly
promise. The current iOS bridge supports a suspended existing engine; cold-process
grants cannot safely bootstrap the UI-owned WAL/account graph and exit without
starting capture. Android reuses the existing foreground-task repeat callback and
main isolate. Neither platform starts a second capture engine for sync.
