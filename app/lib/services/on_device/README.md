# Mobile on-device overflow

Everything, including the enhanced iOS freemium provider, is behind the default-off
`mobile-on-device-overflow` gate, except the phone-first path below.

**Phone-first free tier (SCA-6157 C).** A free user's upload over this month's cloud minutes is
answered `kept_on_device` when the app sent `X-Omi-Phone-First: 1`. The app sends it only while
the runner is on (`mobile-on-device-runner-disabled` unset), `mobile-phone-first-disabled` is unset,
and this phone can run an engine (`OnDeviceTranscriptionController.phoneFirstCapable`), as evaluated
in this process: until the controller has read both kill gates since launch, uploads and the
subscription read go without the header and nothing is skipped (`PhoneFirst.update`). Kept WALs
(`keptForAllowance`) run on this runner with no overflow opt-in and the same default schedule
(while charging); a missing model starts its Wi-Fi-only setup. `mobile-on-device-overflow` is not
read on this path and still holds the at-cap storefront. When a subscription read from the last
15 minutes (same UTC month) says the free account has 0 cloud seconds left, the app keeps new audio
on the phone without uploading it (`PhoneFirst.knownOutOfMinutes`); with no fresh read it uploads
and the server decides. Plan & Usage and On the Way show the kept
hours with Process on Phone Now, Use This Month's Minutes and Upgrade
(`pages/held_audio/held_audio_cards.dart`). A kept recording this phone cannot transcribe (no engine, or
speech recognition is denied for Apple's older recogniser), or has not transcribed after 48 hours, goes to
the cloud once (`PhoneReturn`). Uploads say so in `X-Omi-Phone-Return`: `ready` when this app can give a
recording back, `used` when this one already came back. A debug build can override it with
`--dart-define=OMI_ON_DEVICE_OVERFLOW=true`. No remote flag is changed by the app.

The existing WAL / native batch writer owns audio. `on_device_only` excludes a WAL
from all cloud-audio drains; `omibatchoverflow` identifies native batch files in
the existing recordings directory. The account-owned WAL index commits results
before the conversation provider publishes them. Every asynchronous operation
is fenced by the WAL session generation; retries use a stable from-segments
`client_session_id`. Input is decoded in independent 30-second windows, with
word times from native engines and one unlabeled voice.

Apple SpeechTranscriber is preferred on supported iOS 26 devices/locales. Its
assets use AssetInventory reservations and OS installation progress. Parakeet
TDT (v2 for English, v3 for its other 24 European languages) uses FluidAudio revision
`19600a485baa4998812e4654b70d2bab8f2c9949` on iOS 17+. The app remains iOS 15:
a separate iOS-17 framework is embedded and dynamically loaded after an
availability check. Older/unsupported locales retain lower-quality SFSpeech.
Android arm64 automatically uses Parakeet TDT v3 (sherpa-onnx, 640 MiB)
for its 25 European languages when RAM is at least 4.5 GiB and the CPU
supports the bundled ONNX Runtime. Where Telegram has a pack, other phones and
languages use TinyASR (about 30–38 MiB compressed). TinyASR reads the
bundled Silero weights in Rust, including on SME CPUs without SME2.
Empty and multi-language settings use the device locale. Each recognition
uses one decoder language, with no guessing for unsupported languages.
For previously supported languages without a Telegram pack, including
Catalan and Tagalog, ONNX-compatible phones use Whisper tiny (99 MiB)
only when Parakeet cannot cover them. With no compatible model, audio
stays pending. Legacy Whisper and SenseVoice picks resolve to TinyASR,
and only their obsolete batch model directories are removed on refresh.

The reader can pick a compatible model instead of Auto. Held recordings may need
one temporary pack per run for their saved language. Replay removes it
after use and keeps the primary installation. Downloads require Wi-Fi and
charging by default. Losing either pauses a transfer. HTTP range requests
resume partial files, and SHA-256 verifies each file. Changing the choice
deletes the other model. When the language moves to a model that is not installed, its audio stays
pending and the status offers that download. The live on-device STT setting (Settings ›
Transcription) still uses whisper.cpp. iOS Parakeet v2 is approximately 443 MiB and v3 461 MiB;
there is no Omi package download for Apple speech.
Wi-Fi-only setup checks connectivity and cancels native setup if Wi-Fi leaves.
Apple ultimately manages its asset lifetime; there is no remove-model button
for OS-managed engines.

The default policy runs while charging. The existing UIDevice / BatteryManager
channel supplies power. Foreground checks run every 30 seconds, and Transcribe
Now runs the same pipeline. iOS BGProcessingTask requests external power for
charging runs and reschedules after completion/expiry; iOS decides when they
execute. Background execution and cold-launch behavior need phone acceptance.
Android uses WorkManager charging constraints and a retained headless Dart
entry point. A live UI engine is reused; UI startup fences a headless writer
before loading the shared WAL index. Workers have an eight-minute time budget
and retain audio for retry if stopped. Both OS schedulers are best effort. “As you talk” works from finalized
WAL/native batch files, so its latency includes the existing file rotation
boundary (native pendant batches currently rotate at 15 minutes).

Foundation Models availability is checked at runtime. Fresh sessions summarize
bounded UTF-8 chunks, then reduce notes to the projection limits. A local summary
uses the existing hash-bound `client_processing` contract with `runtime=local`.
Transcript text and the display projection are submitted to the normal
from-segments path; original audio stays on the phone. Unsupported devices use
cloud processing of transcript text. No live-STT hours are consumed by this
ingestion path. “Keep everything on this phone” creates transcript-only local
conversations and sends neither audio nor transcript nor summary.

`/reprocess` regenerates intelligence from the saved transcript; it does not
rerun STT. The cloud re-transcription action stays hidden for these recordings.
Phone energy, thermal behavior, unattended scheduling, phone throughput, and
long-session conversation boundaries remain unmeasured. Automatic runs wait
while the phone reports serious thermal pressure, charger or not (see
`.github/agent-docs/on-device-speech.md`, Heat); how often that happens in the
field is also unmeasured. Mac benchmark numbers
are disagreement with cloud, not truth-labelled accuracy.

## Server-held replay

The server keeps audio while the phone attempts transcription. A separate
per-owner SQLite queue in backup-excluded storage keeps hashed job references,
timing and retry state. Its per-owner key in secure storage seals prepared
transcripts and exact commit bodies. No WAV is added to the queue. Sign-out
fences work by session. Accepted account deletion erases the owner's queue
and key, including on interrupted deletion recovery.

Before a GET or commit, a claim reserves the next attempt. Failures and
interruptions retry silently after one hour, then 24 hours, each with up to
five minutes of positive jitter. Further retries wait 72 hours each. Longer
server delays survive restart. Version 0 receipts keep their elapsed time,
jitter and attempt counts. A retry is eligible on the next ordinary drain.
Empty, invalid and oversized output leaves the recording held.

Only a full acknowledgement releases the frozen request. After a lost response
the same authenticated owner can repeat the exact request once, even when the
job disappeared from the manifest. A conflict or missing entry cannot confirm
settlement. A digest retained for one hour suppresses stale concurrent reads.

The scheduling rollback flag is `mobile-held-replay-backoff-disabled`.
It restores GET cadence without discarding claims, receipts, server delays
or pending commits. There is no Activity action or automatic deletion.

When tracking is enabled, the next first-page manifest request carries four
best-effort counts in `X-Omi-Held-Failures` in the order empty, invalid,
quarantined, interrupted. Expired claims count once. Counts are capped at
9,999 per reason and carry no text or identifiers. A lost request can drop
a sample. Use server job records to measure custody.
