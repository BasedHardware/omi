# Retire v3 builder wakes after account deletion

A builder task queued before a wipe completed could encounter the deletion fence and schedule another
task for the end of its backoff. That task could repeat the cycle even after the wipe removed every
pending recording. The builder now checks the current marker when it encounters the fence. A completed
wipe ends the pass without recording another park or scheduling a successor. Pending wipes still park
so a restored account can resume its work.

See the [recording-derived conversations contract](../conversations-v3.md#recording-derived-conversations-v3).
