# Closing the display stream while it reopens no longer ends the recording

A provider connection that has been quiet is closed and reopened with the next sound. For the display-only stream of an
open live page (`routers/listen/watched_stream.py`) the receive loop waits for that reopen. The stream's own check runs
every second and closes it when the last page report is too old or the session is no longer admitted. Closing cancels
the reopen, and that cancellation reached the receive loop, which took it for its own end and stopped the session.

Now a cancelled reopen counts as a failed display send. A cancellation of the receive loop itself still ends it. The
sound was already archived before the display send and stays so. A page-close message from the phone could not cause
this: it is read by the same loop and waits behind the frame.

An account whose deletion is being enforced (`owner_persistence_blocked`) is no longer admitted: no stream opens, and
an open one closes with the next sound or the next check. Lines not yet handed to the phone's writer are dropped. This
does not reach what was handed over before: sound in the provider queue can go out until the stream is closed, and a
line that is being sent still arrives.

If the session ends while the check is closing the stream, the end of the stream's own task closes it. Before, the
stream was no longer listed at that point and its provider connection stayed open.
