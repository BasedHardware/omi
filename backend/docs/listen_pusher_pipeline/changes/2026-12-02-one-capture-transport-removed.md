# 2026-12-02: reliability experiment `one_capture_transport` removed

The experiment is deleted, both halves. On an admitted account the app kept pendant audio off a
listening connection the server only kept for batch and relied on the phone-file upload. That upload
does not run with Auto-Sync off, so such an account recorded nothing. The flag store rule was already
inactive; the code now equals the experiment-off path, so nothing changes for any account.

## What is gone

- **Listen.** The on-phone preview grant no longer reads how the session is transcribed: there is no
  `live_session` refusal (`omi_listen_local_preview_sessions_total{outcome}` loses that value) and no
  rule read before admission. The Standard cohort grant no longer requires a batch session at renewal.
  `mobile_batch_admission` never carries `server_batch_only`.
- **App.** Every pendant packet the phone-file journal does not take is sent on the connection, as
  before the experiment. Safety copies are always tagged with the server's recording row, a connection
  that did not ask for the preview is not held for its first answer, and the live-words layer no longer
  asks capture whether it may run.
- The two notes that described the experiment (`2026-11-30-one-capture-transport.md`,
  `2026-12-01-standard-grant-session-mode.md`) and its paragraph in
  [Mobile local-preview lane](../../listen_pusher_pipeline.mdx) are deleted.

## What stays

`server_batch_only` on `ready` and in conversation `external_data` predates the experiment
(`config/server_batch.py`) and is unchanged. `end_open_conversation`, `vendor_recognizer_on_opened_app`
and `live_words_cascade` are unchanged.

## Released clients

TestFlight 1.0.603 (builds 1671 to 1682) contains the app half. It acts only when `GET /v1/flags`
reports `one_capture_transport` on, and the store reports it off or not at all, so those builds stream as
before. They read `server_batch_only` on `mobile_batch_admission` as optional; absent is "not said".

## Evidence

- Incident and flag history: https://github.com/BasedHardware/omi/issues/27127
- Removal: https://github.com/BasedHardware/omi/pull/27130
- Tests that pin the remaining behaviour: `backend/tests/unit/test_local_preview_lane.py`,
  `backend/tests/unit/test_mobile_standard_batch.py`, `app/test/services/live_preview/`,
  `app/test/services/capture/`.
- Prod check after the rule went inactive (Dec 2 22:49 UTC): the affected account's recording rows carried
  `server_batch_audio_received=True` again within 71 s of its deny, and conversations were written from them.
