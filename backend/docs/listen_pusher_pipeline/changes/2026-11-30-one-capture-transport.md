# One capture transport per listen session (experiment `one_capture_transport`)

> Historical experiment results. The current client only suppresses frames appended to the granted
> file journal. It streams on refusal or while awaiting the server's answer.
> [Current routing and recovery](2026-12-03-one-transport-only-on-uploading-phones.md).

> **Key since 2026-12-03: `one_capture_transport_v2`.** This note keeps the name the experiment had when it
> was written. The key `one_capture_transport` is retired and its flag store rule must stay inactive; see
> [one transport only on uploading phones](2026-12-03-one-transport-only-on-uploading-phones.md).

[Admission contract](../../listen_pusher_pipeline.mdx#mobile-standard-batch-admission-default-off).

**What changed.** One Omi flag store rule, `one_capture_transport` (default off, per account), switches two
halves:

- **Backend.** The phone-file grant (`mobile_standard_batch` with `local_preview`) is given only to a session
  the server itself transcribes in batch (`server_batch_only`). A session it recognises live is refused with
  the new outcome `live_session` in `omi_listen_local_preview_sessions_total`, is not deferred, opens its
  provider stream from the first frame and gets no grant on renewal. `mobile_batch_admission` carries
  `server_batch_only`, true or false, on every renewal.
- **App.** On a socket whose latest `server_batch_only` is true, pendant audio is not sent. A packet goes into
  a phone file, or stays in the safety copy when the journal declines it; both upload through
  `/v2/sync-local-files`. Packets are held until `ready` (the existing 10 s verdict hold) so none reaches a
  batch-only socket first. The safety copies of a conversation window in which pendant audio was kept off
  the socket are not stamped with the socket's recording row; this is decided per window, not by the
  socket's mode when the conversation closes, and the phone microphone's audio, which is always sent, keeps
  its stamp. A packet the safety copy refused is still sent, and capture end still hands not-yet-durable
  copies to an open socket: custody comes before the rule. The app half acts only for an account that also
  has `end_open_conversation` (see the limits below).

**Why.** Today a session can use both transports for the same audio, in both directions:

- A batch-only phone session streams most of its pendant audio although it holds the phone-file grant, and
  uploads safety copies of the same audio. In a production sample of accounts with socket record units, about
  two thirds of the socket-unit audio was also present as phone-upload units of the same account, each
  transcribed on its own, and the phone-upload unit was usually admitted first. Safety copies stamped with the
  recording row are instead refused `record_capture_pending`; those refusals are about 70% of upload requests.
- A session the server recognises live (a language batch does not take, for example) is still given the
  phone-file grant. Its audio then also reaches batch as fresh phone files, on paid recognisers, while its
  live stream stays the transcript the person sees.

With the experiment on, a batch session's audio travels once, as files, and a live session's audio travels
once, on the socket.

**What it does not change.** A batch-only session already sends no audio to a live recogniser, so nothing a
person sees comes from the socket audio this removes: the on-phone preview and `/v4/live-words` have their own
feeds. The socket stays open for the grant lease, End and status. Audio a live session's phone captures
with no connection still arrives later as files and is transcribed in batch.

**Known limits.**

- A phone holding the Standard grant without the preview (`mobile-standard-batch` cohort or percent) stops
  journaling while a transcript is on screen; under the experiment those packets go to the safety copy, not
  to the socket.
- Frames a socket receives before the app learns its mode are bounded by the verdict hold; after a hold
  timeout the held frames are sent, as for an unanswered preview request.
- The app half needs a server that states the mode on renewal to follow a mid-session change; against an
  older server it uses the mode `ready` gave for the life of the socket.
- End needs `end_open_conversation` on the same account, so the app half does nothing for an account
  without it: pendant audio is sent as today. Without that guard a batch session would have no socket
  audio, and the baseline End, which finalizes the socket's recording row, would close nothing and leave
  the conversation open until the silence rule. On a local stack running this change, End did not close a
  conversation fed only by files within three minutes without that experiment, and closed it in two
  seconds with it. The server half has no such need (a live session still sends its audio on the socket)
  and reads its own rule alone. The two rules are bucketed separately, so a percent step of this
  experiment reaches only the accounts `end_open_conversation` also admits.
- A renewal can change a session's mode inside one conversation window. Such a window is left untagged
  whole: the part that was sent on the socket also uploads as files and is transcribed a second time. No
  part is left waiting for a recording row that does not hold it.
- The rule covers the grant that comes with the on-phone preview. An account that holds the Standard grant
  through the `mobile-standard-batch` cohort or percent keeps it for a session the server recognises live
  too, at start and on every renewal, so that session's audio can still arrive both ways. Whether the
  Standard grant should follow the same rule was decided in the
  [December 1 follow-up](2026-12-01-standard-grant-session-mode.md), which supersedes this limitation.
- Stored text then depends on the phone's upload queue alone. Uploads are serial, so new files wait behind
  older ones, including safety copies stamped with a recording row that the server keeps refusing. With the
  experiment off the socket carries the same audio at once and hides that wait.

**Rollout.** Off for every account until a rule admits it. Rollback is deactivating the rule: the backend
decides per session start and the app per packet, and nothing is migrated.

**Evidence.** `tests/unit/test_reliability_experiment_one_capture_transport.py` (admission, renewal payload,
the provider stream a refused live session opens, the rule learned before admission reads it),
`testing/e2e/test_one_capture_transport.py` (the real app over a real socket that sends no audio: start
and renewal for a batch and a live session, experiment on and off) and
`app/test/services/capture/one_capture_transport_test.dart` (production capture controller, journal and safety
copy over a scripted pendant and socket: no socket audio on a batch-only socket, declined packets stay in the
safety copy, hold until the first answer, live sessions unchanged, renewal turns sending on and off, nothing
without `end_open_conversation`, untagged safety copies per window, a mode change mid-window, the phone
microphone's copies).

On a local stack, a scripted phone that kept a batch-only socket silent and uploaded phone files got every
file accepted, one batch unit per stretch of audio, a working End and a new conversation for later speech;
the same script streaming and uploading copies reproduced two batch units for the same audio.

On a test iPhone with a pendant and a person speaking, against a local stack whose server did not have this
change (the app took the session mode from `ready`): with the experiment off every second of pendant audio
was sent on the socket and also uploaded as safety copies, and about nine tenths of the capture time ended
up in two batch units. With it on, no pendant audio was sent on the socket for 50 minutes, two socket
reconnects included; every packet went into untagged safety copies, which the server accepted; 0.3% of the
capture time was held by two units; live words kept showing on the open conversation. New files reached the
server a median of about 100 seconds after capture and some much later (a few seconds with the experiment
off), because that phone's queue also held a large backlog of older files. An End tapped on the phone was
recorded by the server; that it closed the conversation was not confirmed on the phone when this was
written, because the local stack was still working through that backlog.

Scope of that phone run (2026-12-01): one test iPhone with a pendant, the app half only. The server half
was checked on a stack built from this branch with a phone simulator, not a phone. Not covered on a
device: a phone against a server running the server half, the phone-file journal (every packet of the run
went to safety copies), a phone left locked for hours, Android. The run predates the changes made in
review (the per-window rule for untagged copies, the guard on `end_open_conversation`); the tests above
are their only evidence.
