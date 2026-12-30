# Keep one Windows recording until its first words

On a live Windows desktop socket, the initial recording end time can stay at creation through several quiet
timeouts. Even a short binary keepalive can register audio, which prevents empty cleanup. Opening a successor
each time leaves those recordings in progress and changes the destination for delayed words.

Listen now keeps the same writable recording until it has transcript segments, photos or a content marker.
The ordinary quiet timeout then applies. External closure, reconnect admission, batch ownership and the
[recording session contract](../sync-and-recovery.md) are unchanged. No flag or client upgrade is required.
The change does not retry transcription, override limits or remove previously registered audio.

The Windows cases in `tests/unit/test_listen_lifecycle_epoch_loop.py` cover two quiet deadlines, delayed
first words, reconnect eligibility and the subsequent single finalization request with polling and cached reads.
