# Mobile voice enrollment

The app has one way to teach Omi the owner's voice: free talk. The reader is
asked to "Tell Omi about your week" and talks for a few sentences while the live
transcript comes in. Their talk becomes a real conversation on Home, and its
audio becomes their voice profile.

## Where it lives

- `app/lib/pages/voice_profile/teach_voice_view.dart` (`TeachVoiceView`) is the
  whole experience: instruction and example topics, a transcript box shown from
  the start with a sound meter, voice-sample progress, Continue (after 15 words)
  and Skip. Hosts supply only the frame and their analytics names.
- First run: `FirstMemoryStep` (`app/lib/pages/onboarding/first_memory/`) puts
  it in the Pocket onboarding card. It listens through the connected Omi; with no Omi it listens
  through the phone microphone when the capture layer says the phone may record
  (`CaptureProvider.canStartPhoneMic`: not behind the kill switch, a call or another owner).
  Allow microphone and Open Settings only grant access. Start Recording is always a separate tap.
  The phone path shows a level meter and keeps the recording in memory until the user decides.
  When the phone may not record either, first run goes past the step to the survey
  (it never asks to pair a second time).
- Home's "Teach Omi your voice" card and Settings > Voice Profile open
  `VoiceProfilePage` (`app/lib/pages/voice_profile/voice_profile_page.dart`)
  through `openVoiceProfile`. The card shows only with a connected Omi and no
  profile (`HomeProvider.hasSpeakerProfile`).
- Capture: `PipelineActivationCapture`
  (`app/lib/pages/voice_profile/activation_capture.dart`) records through the connected Omi using the app's own capture
  pipeline (live transport; Transcribe Later is suspended while it runs). With `phone: true`
  (first run, no Omi) it starts a bounded phone draft through `CaptureProvider.startPhoneDraft`.
  Phone audio never supplies an enrollment sample. Home can offer that later with a connected Omi.

## What Continue does

- The recording is closed with `forceProcessingCurrentConversation`, so the
  conversation is summarized now and lands on Home. Continue does not wait for it.
- On the phone, Stop Recording, Skip, Back, an interruption or the two-minute limit stop input.
  If there is audio, Save commits it to normal phone sync. Discard drops it. A failed Save keeps
  the choice available. Forced removal discards an unapproved draft. A second Back on the
  decision screen cannot choose for the user.
- Only a connected Omi supplies voice enrollment audio. Its decoded PCM is uploaded
  to `POST /v3/upload-audio` in the background when it has at least 6 seconds of
  audio and 10 words. Only a 200 sets `hasSpeakerProfile` and fires
  `Speech Profile Upload Succeeded` / `Speech Profile Embedding Stored`;
  failures fire `Speech Profile Upload Failed` and the Home card stays.
- First run records a sample only when no profile exists. The standalone page
  (`standalone: true`) always records one and replaces the profile, then
  restores Transcribe Later if it suspended it and reconnects live capture
  (`onRecordProfileSettingChanged`) once the upload succeeds.
- Skip, Back and leaving the screen cancel the Omi dictation without a conversation.
  Phone onboarding follows the explicit decision above.
- The standalone page never stops, pauses or absorbs a recording the reader
  already has running (it may be a meeting): any phone recording, or an Omi
  conversation with words, photos or an open server conversation
  (`liveTranscriptStartedAt`). `recordingInProgress` is checked before capture
  is touched and again after every await in `start()`; the page shows why it
  did not start (no Continue). At Continue, a conversation the server says
  began before the page (its transcript landed late) is neither
  force-processed nor used as the voice sample.
- An Omi recording for Transcribe Later is not busy: the page turns Transcribe
  Later off exactly as the Settings toggle does (same session, transport
  flipped), and the native batch writer finalizes the open file on that edge
  (`BatchAudioWriter.swift`, `OmiBatchAudioWriter.kt`), so it uploads as usual.
- Stopping the page's phone recording always resumes an Omi that connected and
  was parked behind it (`resumeHandedOffPendant: true`; a no-op otherwise). Pausing and
  resuming cannot work: the dictation runs through the same capture session, so
  it would land in that recording's conversation and close it.

## Verification

Phone checklist with a synthetic microphone and isolated storage

- Check unasked, denied, allowed and returned-from-Settings states. None starts capture until Start Recording.
- Check Stop Recording, Skip, Back and interruptions. Verify the microphone is off before deciding.
- Hold the microphone stop open during an interruption. Tap Skip while it is stopping, then release
  the last frame. Verify a single Save or Discard choice, with all frames retained on Save.
  An empty take or an account change must never offer the old recording for review.
- Check no upload or durable copy before Save, one indexed recording on Save and none on Discard.
- Exercise a failed save, a repeated tap, backgrounding and a replacement session.

From `app/`:

```sh
flutter test test/widgets/teach_voice_view_test.dart test/widgets/voice_profile_running_recording_test.dart test/widgets/onboarding_header_spacing_test.dart test/widgets/onboarding_phone_first_memory_test.dart
```

Visual audit: `onboarding-first-memory`, `onboarding-first-memory-phone`,
`settings-voice-profile`, `settings-voice-profile-device`,
`settings-voice-profile-microphone`, `settings-voice-profile-recording`. Physical-device acceptance still requires
real speech, a conversation on Home, and `GET /v3/speech-profile` turning true
against a dev backend.

Voice enrollment requires a real `HOSTED_SPEAKER_EMBEDDING_API_URL` service and
speech-profile storage. Missing service configuration returns 503 even when
transcription works. Local device QA must check the embedding service and
`GET /v3/speech-profile/status`; a transcript alone is not enrollment.

## Labeling other speakers

Mobile preserves the backend's canonical `speaker_id`; provider labels are not
rewritten. Installed older mobile builds still parse labels. macOS, Windows and
web domain adapters still need a separate canonical-ID adaptation review.

The name sheet edits the selected segments, including previously assigned ones.
Selecting every related segment explicitly sets a speaker-wide default. Labels
are painted only after the REST assignment succeeds; failed saves remain in the
sheet. All assignment routes share the transactional manual command. Name-only
suggestions populate this sheet without creating contacts until accepted.

People shows stored voice readiness, not an enrollment guarantee. A clean labeled
sample with saved audio can teach a later conversation, but live teaching remains
best-effort; labeling before audio arrives or a failed/crashed attempt can be lost.
Reassigning is the current retry. Private-cloud-off suppresses new saved capture
audio; it does not erase earlier samples or universally disable recognition.
On-device/custom STT and multiple people sharing a phone-call channel do not gain
automatic diarization or acoustic recognition from this change.

A changed saved label on summarized completed content offers Reprocess
Conversation beside the transcript. It runs only on a tap; failed regeneration
keeps the label and action. It is not proof that the earlier summary used an
unnamed speaker. No exact historical summary receipt is stored.
