# An unavailable account check loses no received sound

Before, when the account check could not be read during a recording (close code 1013), frames that waited behind a slow
one were lost. uvicorn hands out nothing from its queue once its own close is done, and the session was then cancelled
together with the frame it was working on. The recording also lost its last usage and its Finish, and its next
connection was refused for up to five minutes.

## The sound

`ReadOut` in `utils/ws_drain.py` first takes what has already arrived off the socket and only then sends the close: to
a phone that has gone, that close is done at once. The receive loop reads the messages up to the disconnect, and the
session ends as after an ordinary hang-up. Reading ahead takes at most one second, and one session holds at most
1,024 messages or 1 MiB itself. If the loop has not read everything within 5 seconds of the close, the session is
cancelled as before.

## The storage setting

`owner_check_unavailable` is set when the check could not be read. From then on the archive reads the storage setting
again before each write, retries included:

- off: the sound is dropped and counted as `consent_off`, and nothing is confirmed to the phone;
- unreadable: the sound waits and is retried like any refused write.

The pusher gets no sound from then on if storage was on, because it reads the setting only once, when it starts.

## The end

Teardown asks the account check again, up to five times over 15 seconds, or once when the pod shuts down. Only an
answer that the account is not being deleted lets it write the last usage, carry out Finish and release the recording.
Without an answer nothing is written, and the recording is freed by its 300-second lease as before.

A refused account (close code 4005) still ends at once and is not asked about again. The restart close (1012) is
unchanged.
