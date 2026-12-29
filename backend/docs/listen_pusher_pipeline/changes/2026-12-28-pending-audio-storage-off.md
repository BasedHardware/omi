### Keep pending audio until its normal expiry when storage is turned off

Turning cloud storage off no longer erases audio that workerd accepted before the switch. The audio stays in staging until
the bucket's age rule deletes it. Switching on or off never moves that date.

While storage is off:

- the audio is not saved for playback and cannot be played. Workerd does not claim it or ask for a save, and Python reads
  the account again before and after each write;
- new uploads are refused, as before. A piece that arrived between the switch and its notice is erased once it is
  transcribed, as before.

Once storage is on again, the saver takes the recording up where it stopped. A save that was running during the switch
leaves its session owed, so a refusal is not final while the copy exists.

Deleting a recording or a conversation, erasing an account and moving to end-to-end encryption still erase the audio at
once, also while storage is off. Legal holds are unchanged. The
[tests](../../../../backend-go/internal/adapters/sessionprivacy/README.md) cover each case.

Ships with workerd alone, without a schema or setting change. The previous workerd erases on the switch again, so rolling
back also erases what waits for owners who have storage off.
