# Mobile QA checklists (app contributors)

Internal testing guidance for app contributors — moved out of the public docs
(docs.omi.me) because it churns with the app. Verify against the current code
before relying on it; the owning tests are the source of truth.

## Mobile first-run onboarding

After sign-in and consent, [Pocket](../lib/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart)
owns the permission screens, pairing, and the first conversation. Its first
conversation uses the shared voice enrollment view below. The separate pendant
tour starts with a button lesson and is also available from Device Settings.
Returning users with missing permissions use the permissions interstitial.

## Testing mobile voice enrollment

Onboarding, Home's "Teach Omi your voice" card and Settings > Voice Profile
share one screen (`TeachVoiceView`): free talk with a live transcript; the talk
becomes a conversation and its audio the voice sample. Run the regressions from
`app/`:

```bash
flutter test test/widgets/teach_voice_view_test.dart
```

For device verification, use the dev flavor and dev backend. Check talking, Skip, and the Connect Device prompt on the onboarding step and from Settings.
Continue is a navigation event: verify the conversation on Home and the upload
result (`GET /v3/speech-profile`) separately.

## Fleet telemetry for app contributors

The backend accepts aggregated operational summaries at `POST /v1/telemetry/fleet`
with the app's Firebase ID token. Client integrations should follow the checked-in
[fleet schema](../../backend/telemetry/fleet_schema.json)
and [transport contract](../../backend/telemetry/README.md).
Aggregate locally, normally over 15 minutes, and coalesce background flushes within
the per-account budget. Use only registered events, outcomes and histogram edges;
do not include recording content, user/device identifiers, or free-text errors.

## Testing transcription settings and connectivity

From `app/`, run the hermetic connection, credential and retention regressions:

```bash
flutter test test/unit/connectivity_service_test.dart test/unit/stt_request_credentials_test.dart test/widgets/transcription_settings_recovery_test.dart test/services/capture/transcription_settings_retention_test.dart
```

These exercise network handovers and settings saves without a live provider.
Physical CV1 testing must separately verify Wi-Fi/cellular transcription and
Offline Sync. Preserve local recordings while investigating; do not clear app
data or reset a device to change transcription providers.
